import re

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django.views.generic import ListView

from .linking import BOT_USERNAME_PATTERN, issue_code, unlink
from .models import Delivery, TelegramLink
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
    return render(request, "monitoring/settings.html", {
        "bot_available": bot_available, "linked": linked, "link_url": url,
    })


@login_required
@require_POST
def telegram_unlink(request):
    unlink(request.user)
    return redirect("monitoring:telegram")


@method_decorator(never_cache, name="dispatch")
class HistoryView(LoginRequiredMixin, ListView):
    template_name = "monitoring/history.html"
    context_object_name = "deliveries"
    paginate_by = 20

    def get_queryset(self):
        return Delivery.objects.filter(
            user=self.request.user, publication__published_at__gte=timezone.now() - RETENTION,
        ).select_related(
            "publication__source",
        ).prefetch_related("matches").order_by("-created_at", "-pk")
