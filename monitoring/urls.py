from django.urls import path

from . import views

app_name = "monitoring"

urlpatterns = [
    path("telegram/", views.telegram_settings, name="telegram"),
    path("telegram/desvincular/", views.telegram_unlink, name="unlink"),
    path("historico/remover/", views.remove_history, name="remove_history"),
    path("historico/", views.HistoryView.as_view(), name="history"),
]
