from django.urls import path

from . import media_views, source_views, views

app_name = "monitoring"

urlpatterns = [
    path("fontes/", source_views.my_sources, name="sources"),
    path("fontes/solicitar/", source_views.submit_source, name="source_request"),
    path("fontes/<int:pk>/habilitar/", source_views.change_source, {"enabled": True}, name="source_enable"),
    path("fontes/<int:pk>/desabilitar/", source_views.change_source, {"enabled": False}, name="source_disable"),
    path("telegram/", views.telegram_settings, name="telegram"),
    path("telegram/testar/", views.telegram_test, name="telegram_test"),
    path("telegram/desvincular/", views.telegram_unlink, name="unlink"),
    path("historico/remover/", views.remove_history, name="remove_history"),
    path("historico/<int:pk>/imagem/", media_views.history_photo, name="history_photo"),
    path("historico/<int:pk>/imagem/ampliar/", media_views.enlarge_photo, name="enlarge_photo"),
    path("historico/", views.HistoryView.as_view(), name="history"),
]
