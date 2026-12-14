from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.http import JsonResponse
from django.urls import include, path
from django.views.decorators.cache import never_cache
from django.views.generic import TemplateView

from monitoring.policy import RETENTION


def health(request):
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("", TemplateView.as_view(template_name="home.html"), name="home"),
    path("guia/", never_cache(TemplateView.as_view(template_name="guide.html", extra_context={
        "documented_version": settings.DEALWATCH_VERSION,
        "retention_days": RETENTION.days,
    })), name="guide"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("alertas/", include("alerts.urls")),
    path("notificacoes/", include("monitoring.urls")),
    path("admin/", admin.site.urls),
    path("healthz/", health),
]
