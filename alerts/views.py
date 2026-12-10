from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from config.fragments import dialog_redirect, wants_fragment

from .forms import TERM_FIELDS, AlertForm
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


class AlertDialogMixin:
    fragment_template = "alerts/editor.html"

    @method_decorator(never_cache)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def get_template_names(self):
        if wants_fragment(self.request, "dialog"):
            return [self.fragment_template]
        return super().get_template_names()


class AlertFeedbackMixin(AlertDialogMixin, SuccessMessageMixin):
    def form_invalid(self, form):
        if wants_fragment(self.request, "dialog"):
            return self.render_to_response(self.get_context_data(form=form), status=422)
        messages.error(self.request, _("Revise os campos indicados. O alerta não foi salvo."))
        return super().form_invalid(form)

    def form_valid(self, form):
        return dialog_redirect(self.request, super().form_valid(form))


class AlertCreateView(LoginRequiredMixin, AlertFeedbackMixin, CreateView):
    success_message = _("Alerta criado.")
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
        messages.success(self.request, _("Alerta excluído."))
        return dialog_redirect(self.request, response)


@login_required
@require_POST
def set_active(request, pk, active):
    alert = get_object_or_404(Alert.objects.only("pk"), owner=request.user, pk=pk)
    Alert.objects.filter(owner=request.user, pk=alert.pk, is_active=not active).update(
        is_active=active, updated_at=timezone.now()
    )
    messages.success(request, _("Alerta ativado.") if active else _("Alerta pausado."))
    return redirect("alerts:dashboard")
