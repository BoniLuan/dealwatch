from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from config.fragments import dialog_redirect, wants_fragment
from monitoring.filters import format_brl, normalize
from monitoring.matching import assess_offer
from monitoring.price_history import price_history
from monitoring.price_display import present_price

from .forms import MAX_SAMPLE_LENGTH, TERM_FIELDS, AlertForm, AlertTestRulesForm, PublicationSampleForm
from .models import Alert


class OwnedAlertMixin(LoginRequiredMixin):
    model = Alert

    def get_queryset(self):
        return super().get_queryset().filter(owner=self.request.user)


class DashboardView(OwnedAlertMixin, ListView):
    context_object_name = "alerts"
    template_name = "alerts/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            self.object_list.aggregate(
                active_count=Count("pk", filter=Q(is_active=True)),
                paused_count=Count("pk", filter=Q(is_active=False)),
            )
        )
        return context


@method_decorator(never_cache, name="dispatch")
class AlertPriceIndexView(OwnedAlertMixin, ListView):
    context_object_name = "alerts"
    template_name = "alerts/price_index.html"


@method_decorator(never_cache, name="dispatch")
class AlertPriceHistoryView(OwnedAlertMixin, DetailView):
    context_object_name = "alert"
    template_name = "alerts/price_history.html"

    def get_context_data(self, **kwargs):
        products = price_history(self.object, timezone.now())
        page = Paginator(products, 10).get_page(self.request.GET.get("pagina"))
        return super().get_context_data(
            **kwargs, page=page,
            products=[
                {"title": product["title"], "series": [series.display() for series in product["series"].values()]}
                for product in page
            ],
        )


class AlertDialogMixin:
    fragment_template = "alerts/editor.html"

    @method_decorator(never_cache)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def get_template_names(self):
        if wants_fragment(self.request, "dialog"):
            return [self.fragment_template]
        return super().get_template_names()


class AlertFeedbackMixin(AlertDialogMixin):
    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs, max_sample_length=MAX_SAMPLE_LENGTH)

    def form_invalid(self, form):
        if wants_fragment(self.request, "dialog"):
            return self.render_to_response(self.get_context_data(form=form), status=422)
        messages.error(self.request, _("Revise os campos indicados. O alerta não foi salvo."))
        return super().form_invalid(form)

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, self.success_message, extra_tags=self.success_action)
        return dialog_redirect(self.request, response)


class AlertCreateView(LoginRequiredMixin, AlertFeedbackMixin, CreateView):
    success_message = _("Alerta criado.")
    success_action = "created"
    model = Alert
    form_class = AlertForm
    success_url = reverse_lazy("alerts:dashboard")

    def get_initial(self):
        model_id = self.kwargs.get("pk", self.request.GET.get("modelo", ""))
        self.selected_model = None
        if model_id == "":
            return super().get_initial()
        try:
            model_id = int(model_id)
        except (ValueError, OverflowError):
            model_id = 0
        self.selected_model = get_object_or_404(Alert, owner=self.request.user, pk=model_id)
        return {
            "max_price": self.selected_model.max_price_display,
            "is_active": self.selected_model.is_active,
            "allow_unconfirmed_price": self.selected_model.allow_unconfirmed_price,
            "match_mode": self.selected_model.match_mode,
            **{field: getattr(self.selected_model, field) for field in TERM_FIELDS},
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            models=Alert.objects.filter(owner=self.request.user).only("name").order_by("name", "pk"),
            selected_model=self.selected_model,
            form_action=reverse("alerts:create"),
        )
        return context

    def form_valid(self, form):
        form.instance.owner = self.request.user
        return super().form_valid(form)


class AlertUpdateView(OwnedAlertMixin, AlertFeedbackMixin, UpdateView):
    success_message = _("Alerta atualizado.")
    success_action = "updated"
    form_class = AlertForm
    success_url = reverse_lazy("alerts:dashboard")

    def get_context_data(self, **kwargs):
        return super().get_context_data(**kwargs, form_action=self.request.path)


class AlertDeleteView(OwnedAlertMixin, AlertDialogMixin, DeleteView):
    fragment_template = "alerts/delete_content.html"
    http_method_names = ["get", "post", "head", "options"]
    success_url = reverse_lazy("alerts:dashboard")

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, _("Alerta excluído."), extra_tags="deleted")
        return dialog_redirect(self.request, response)


@login_required
@require_POST
def set_active(request, pk, active):
    alert = get_object_or_404(Alert.objects.only("pk"), owner=request.user, pk=pk)
    Alert.objects.filter(owner=request.user, pk=alert.pk, is_active=not active).update(
        is_active=active, updated_at=timezone.now()
    )
    messages.success(
        request, _("Alerta ativado.") if active else _("Alerta pausado."),
        extra_tags="reactivated" if active else "paused",
    )
    return redirect("alerts:dashboard")


@never_cache
@login_required
@require_POST
@sensitive_post_parameters("sample", *TERM_FIELDS, "max_price", "allow_unconfirmed_price")
@sensitive_variables("text", "sample")
def test_alert_rules(request, pk=None):
    template = "alerts/test_result.html"
    alert = None
    if pk is not None:
        alert = get_object_or_404(Alert.objects.only("match_mode"), pk=pk, owner=request.user)

    if request.content_type != "application/x-www-form-urlencoded":
        return render(request, template, {"error": _("Use o formulário para testar o alerta.")}, status=415)
    # A valid Unicode sample and all three rule fields fit even when URL-encoded.
    length = request.META.get("CONTENT_LENGTH") or "0"
    if not length.isascii() or not length.isdecimal():
        return render(request, template, {"error": _("A solicitação de teste é inválida.")}, status=400)
    if len(length) > 6 or int(length) > 128 * 1024:
        return render(request, template, {"error": _("O texto e as regras ultrapassam o limite do teste.")}, status=413)

    rules = AlertTestRulesForm(request.POST, instance=alert)
    sample = PublicationSampleForm(request.POST)
    rules_valid, sample_valid = rules.is_valid(), sample.is_valid()
    if not (rules_valid and sample_valid):
        return render(request, template, {"forms": (rules, sample)}, status=422)

    text = sample.cleaned_data["sample"]
    rule = rules.to_filter()
    result, decision, offer = assess_offer(rule, text)
    groups = []
    configured = rules.instance.rule_terms
    for key, passed, label in (
        ("required", result.required, _("Termos obrigatórios")),
        ("alternative", result.alternatives, _("Termos alternativos")),
        ("excluded", result.excluded, _("Termos negativos")),
    ):
        group = {"label": label, "passed": passed, "found": [], "missing": [], "variants": []}
        for term in configured[key]:
            if key == "excluded":
                found = normalize(term) in result.negative_matches
            else:
                witness = result.positive_matches.get(normalize(term))
                found = witness is not None
                if found and normalize(witness) != normalize(term):
                    group["variants"].append((term, witness))
            group["found" if found else "missing"].append(term)
        groups.append(group)

    return render(request, template, {
        "evaluation": result,
        "match_mode": rules.instance.get_match_mode_display(),
        "groups": groups,
        "price": format_brl(decision.cents),
        "offer_price": present_price(decision.snapshot()),
        "product_title": offer.quality.title if offer else "",
        "commercial_link_found": bool(offer and offer.quality.commercial_url),
        "unverified_limit": rule.max_price_cents is not None and decision.cents is None and rule.allow_unconfirmed_price,
        "limit": format_brl(rule.max_price_cents),
    })
