from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from .forms import AlertForm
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


class AlertCreateView(LoginRequiredMixin, CreateView):
    model = Alert
    form_class = AlertForm
    success_url = reverse_lazy("alerts:dashboard")

    def form_valid(self, form):
        form.instance.owner = self.request.user
        return super().form_valid(form)


class AlertUpdateView(OwnedAlertMixin, UpdateView):
    form_class = AlertForm
    success_url = reverse_lazy("alerts:dashboard")


class AlertDeleteView(OwnedAlertMixin, DeleteView):
    http_method_names = ["get", "post", "head", "options"]
    success_url = reverse_lazy("alerts:dashboard")


@login_required
@require_POST
def set_active(request, pk, active):
    alert = get_object_or_404(Alert.objects.only("pk"), owner=request.user, pk=pk)
    Alert.objects.filter(owner=request.user, pk=alert.pk, is_active=not active).update(
        is_active=active, updated_at=timezone.now()
    )
    return redirect("alerts:dashboard")
