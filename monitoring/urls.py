from django.urls import path

from . import media_views, views

app_name = "monitoring"

urlpatterns = [
    path("telegram/", views.telegram_settings, name="telegram"),
    path("telegram/testar/", views.telegram_test, name="telegram_test"),
    path("telegram/desvincular/", views.telegram_unlink, name="unlink"),
    path("historico/remover/", views.remove_history, name="remove_history"),
    path("historico/<int:pk>/imagem/", media_views.history_photo, name="history_photo"),
    path("historico/<int:pk>/imagem/ampliar/", media_views.enlarge_photo, name="enlarge_photo"),
    path("historico/", views.HistoryView.as_view(), name="history"),
]
