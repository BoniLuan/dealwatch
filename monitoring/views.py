import re
from datetime import datetime, timedelta
from itertools import groupby
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core import signing
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.views.generic import ListView

from alerts.models import Alert
from config.fragments import dialog_redirect, wants_fragment

from .bot_control import check_state, request_check
from .forms import HistoryFilters
from .history import (
    CONFIRM_MAX_AGE, CONFIRM_SALT, PAGE_SIZE, confirmed_ids, eligible_at,
    filter_history, hide_confirmed, owned_history, removal_scope,
)
from .linking import BOT_USERNAME_PATTERN, issue_code, unlink
from .models import Delivery, TelegramLink


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def telegram_settings(request):
    username = settings.TELEGRAM_BOT_USERNAME
    bot_available = bool(re.fullmatch(BOT_USERNAME_PATTERN, username))
    url = ""
    if request.method == "POST" and bot_available:
        code = issue_code(request.user)
        if code:
            url = f"https://t.me/{username}?start={code}"
    link_id = TelegramLink.objects.filter(
        user=request.user, chat_id__isnull=False,
    ).values_list("pk", flat=True).first()
    linked = link_id is not None
    if request.method == "POST" and not url and not linked:
        messages.error(request, _("Não foi possível gerar o link de vinculação."))
    template = "monitoring/settings.html"
    if request.method == "GET" and wants_fragment(request, "telegram-check"):
        template = "monitoring/check_status.html"
    return render(request, template, {
        "bot_available": bot_available, "linked": linked, "link_url": url,
        "check_state": check_state(request.user, link_id, timezone.now()),
    })


@login_required
@never_cache
@require_http_methods(["POST"])
def telegram_test(request):
    result = request_check(request.user, timezone.now())
    if result == "unlinked":
        messages.warning(request, _("Vincule um chat para testar a conexão."))
    elif result == "limited":
        messages.info(request, _("Aguarde o resultado ou tente novamente em instantes."))
    return redirect("monitoring:telegram")


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def telegram_unlink(request):
    if request.method == "GET":
        template = "monitoring/unlink_content.html" if wants_fragment(request, "dialog") else "monitoring/unlink_confirm.html"
        return render(request, template)
    unlink(request.user)
    messages.success(request, _("Telegram desvinculado."), extra_tags="unlinked")
    return dialog_redirect(request, redirect("monitoring:telegram"))


@method_decorator(never_cache, name="dispatch")
class HistoryView(LoginRequiredMixin, ListView):
    template_name = "monitoring/history.html"
    context_object_name = "deliveries"
    paginate_by = PAGE_SIZE

    def get_template_names(self):
        if wants_fragment(self.request, "history"):
            return ["monitoring/history_results.html"]
        return super().get_template_names()

    def get_queryset(self):
        self.now = timezone.now()
        self.ledger = owned_history(self.request.user, self.now)
        self.history = self.ledger.filter(hidden_at__isnull=True)
        self.filters = HistoryFilters(self.request.GET, history=self.history)
        if not self.filters.is_valid():
            return self.history.none()

        results = filter_history(self.history, self.filters.cleaned_data, self.now)
        return results.select_related("publication__source", "publication__photo").prefetch_related("matches").order_by(
            "-publication__published_at", "-pk",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        deliveries = context["deliveries"]
        context.update(
            groups=[
                (day, list(items)) for day, items in groupby(
                    deliveries, key=lambda delivery: timezone.localtime(delivery.publication.published_at).date(),
                )
            ],
            filters=self.filters,
            removal_filters=urlencode({
                name: self.request.GET[name] for name in self.filters.fields if self.request.GET.get(name)
            }),
            has_filters=any(self.request.GET.get(name) for name in self.filters.fields),
            has_history=bool(deliveries) or self.history.exists(),
            active_count=Alert.objects.filter(owner=self.request.user, is_active=True).count(),
            sent_count=self.ledger.filter(
                status=Delivery.Status.SENT, updated_at__gte=self.now - timedelta(days=7),
            ).count(),
            linked=TelegramLink.objects.filter(user=self.request.user, chat_id__isnull=False).exists(),
        )
        return context


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def remove_history(request):
    fragment = wants_fragment(request, "dialog")
    template = "monitoring/removal_content.html" if fragment else "monitoring/removal.html"
    history_url = reverse("monitoring:history")
    if request.method == "POST":
        try:
            scope = signing.loads(
                request.POST.get("confirmation", ""), salt=CONFIRM_SALT, max_age=CONFIRM_MAX_AGE,
            )
            if scope["owner"] != request.user.pk:
                raise signing.BadSignature
        except signing.BadSignature:
            return render(request, template, {"stale": True, "cancel": history_url}, status=422)

        snapshot = datetime.fromisoformat(scope["snapshot"])
        rows = removal_scope(
            request.user, scope["kind"], snapshot, scope["high"], scope["selected"], scope["filters"],
        )
        digest, _count, ids = confirmed_ids(eligible_at(rows, snapshot), collect=True)
        if digest != scope["digest"]:
            return render(request, template, {"stale": True, "cancel": history_url}, status=422)
        count = hide_confirmed(request.user, ids, snapshot)
        if count:
            messages.success(request, ngettext(
                "%(count)s notificação removida do histórico.",
                "%(count)s notificações removidas do histórico.", count,
            ) % {"count": count}, extra_tags="deleted")
        else:
            messages.info(request, _("Nenhuma notificação foi removida."))
        return dialog_redirect(request, redirect(history_url))

    snapshot = timezone.now()
    visible = owned_history(request.user, snapshot).filter(hidden_at__isnull=True, created_at__lte=snapshot)
    kind = request.GET.get("scope")
    selected = []
    filters = {}
    if kind == "selected":
        selected = request.GET.getlist("delivery")
        invalid_ids = any(not re.fullmatch(r"[0-9]{1,18}", value) for value in selected)
        if len(selected) > PAGE_SIZE or invalid_ids:
            raise Http404
        selected = [int(value) for value in selected]
        if len(selected) == 1 and not visible.filter(pk=selected[0]).exists():
            raise Http404
    elif kind == "filtered":
        form = HistoryFilters(request.GET, history=visible)
        if not form.is_valid():
            return render(request, template, {"stale": True, "cancel": history_url}, status=422)
        filters = {name: value for name, value in form.cleaned_data.items() if value}
        if not filters:
            raise Http404
    elif kind != "all":
        raise Http404

    high = visible.order_by("-pk").values_list("pk", flat=True).first() or 0
    scope = {
        "owner": request.user.pk, "kind": kind, "snapshot": snapshot.isoformat(),
        "high": high, "selected": selected, "filters": filters,
    }
    rows = removal_scope(request.user, kind, snapshot, high, selected, filters)
    digest, count, _ids = confirmed_ids(eligible_at(rows, snapshot))
    scope["digest"] = digest
    title = {
        "selected": _("Remover notificações selecionadas"),
        "filtered": _("Remover todos os resultados dos filtros"),
        "all": _("Limpar o histórico"),
    }[kind]
    return render(request, template, {
        "title": title, "cancel": history_url, "count": count,
        "excluded": max(0, rows.count() - count),
        "confirmation": signing.dumps(scope, salt=CONFIRM_SALT, compress=True) if count else "",
    })
