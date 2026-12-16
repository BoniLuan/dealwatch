from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .models import SourceRequest
from .source_access import available_sources, set_source_enabled
from .source_requests import MAX_INPUT, request_source


class SourceRequestForm(forms.Form):
    channel = forms.CharField(
        label="Canal público", max_length=MAX_INPUT, strip=False,
        widget=forms.TextInput(attrs={"placeholder": "@canal", "autocapitalize": "none"}),
    )


def _render_sources(request, form, status=200):
    receipts = SourceRequest.objects.filter(user=request.user).select_related("proposal").order_by("-pk")
    return render(request, "monitoring/sources.html", {
        "sources": available_sources(request.user),
        "requests": Paginator(receipts, 20).get_page(request.GET.get("pagina")),
        "form": form,
    }, status=status)


@never_cache
@login_required
@require_safe
def my_sources(request):
    return _render_sources(request, SourceRequestForm())


@never_cache
@login_required
@require_POST
def change_source(request, pk, enabled):
    set_source_enabled(request.user, pk, enabled)
    messages.success(request, "Fonte habilitada." if enabled else "Fonte desabilitada.")
    return redirect("monitoring:sources")


@never_cache
@login_required
@require_POST
def submit_source(request):
    length = request.META.get("CONTENT_LENGTH") or "0"
    if not length.isascii() or not length.isdecimal() or len(length) > 4 or int(length) > 4096:
        return HttpResponse("A solicitação excede o tamanho permitido.", status=413)
    form = SourceRequestForm(request.POST)
    if form.is_valid():
        try:
            created = request_source(request.user, form.cleaned_data["channel"], timezone.now())
        except ValidationError as error:
            form.add_error("channel", error)
        else:
            messages.success(request, "Solicitação recebida." if created else "Você já solicitou esse canal.")
            return redirect("monitoring:sources")
    return _render_sources(request, form, status=422)
