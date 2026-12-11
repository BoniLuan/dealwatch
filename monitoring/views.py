import re
from datetime import timedelta
from itertools import groupby

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.views.generic import ListView

from alerts.models import Alert
from config.fragments import dialog_redirect, wants_fragment

from .forms import HistoryFilters
from .linking import BOT_USERNAME_PATTERN, issue_code, unlink
from .models import AlertMatch, Delivery, TelegramLink
from .policy import RETENTION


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
    linked = TelegramLink.objects.filter(user=request.user, chat_id__isnull=False).exists()
    if request.method == "POST" and not url and not linked:
        messages.error(request, _("Não foi possível gerar o link de vinculação."))
    return render(request, "monitoring/settings.html", {
        "bot_available": bot_available, "linked": linked, "link_url": url,
    })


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
    paginate_by = 20

    def get_template_names(self):
        if wants_fragment(self.request, "history"):
            return ["monitoring/history_results.html"]
        return super().get_template_names()

    def get_queryset(self):
        self.now = timezone.now()
        self.history = Delivery.objects.filter(
            user=self.request.user, publication__published_at__gte=self.now - RETENTION,
        )
        self.filters = HistoryFilters(self.request.GET, history=self.history)
        if not self.filters.is_valid():
            return self.history.none()

        results = self.history
        filters = self.filters.cleaned_data
        if filters["period"]:
            results = results.filter(
                publication__published_at__gte=self.now - timedelta(days=int(filters["period"])),
            )
        if filters["status"]:
            results = results.filter(status=filters["status"])
        if filters["source"]:
            results = results.filter(publication__source_id=int(filters["source"]))
        matches = AlertMatch.objects.filter(delivery_id=OuterRef("pk"))
        if filters["alert"]:
            results = results.filter(Exists(matches.filter(name=filters["alert"])))
        if filters["q"]:
            term = filters["q"]
            query = Q(publication__source__name__icontains=term) | Q(
                Exists(matches.filter(name__icontains=term)),
            )
            number = term.removeprefix("#")
            if re.fullmatch(r"[0-9]{1,18}", number):
                query |= Q(publication__message_id=int(number))
            results = results.filter(query)
        return results.select_related("publication__source").prefetch_related("matches").order_by(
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
            has_filters=any(self.request.GET.get(name) for name in self.filters.fields),
            has_history=bool(deliveries) or self.history.exists(),
            active_count=Alert.objects.filter(owner=self.request.user, is_active=True).count(),
            sent_count=self.history.filter(
                status=Delivery.Status.SENT, updated_at__gte=self.now - timedelta(days=7),
            ).count(),
            linked=TelegramLink.objects.filter(user=self.request.user, chat_id__isnull=False).exists(),
        )
        return context
