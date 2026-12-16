from django.urls import path

from . import views

app_name = "alerts"

urlpatterns = [
    path("precos/", views.AlertPriceIndexView.as_view(), name="price_index"),
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("testar/", views.test_alert_rules, name="test_rules"),
    path("<int:pk>/testar/", views.test_alert_rules, name="test_saved_rules"),
    path("novo/", views.AlertCreateView.as_view(), name="create"),
    path("<int:pk>/duplicar/", views.AlertCreateView.as_view(), name="duplicate"),
    path("<int:pk>/editar/", views.AlertUpdateView.as_view(), name="edit"),
    path("<int:pk>/precos/", views.AlertPriceHistoryView.as_view(), name="price_history"),
    path("<int:pk>/pausar/", views.set_active, {"active": False}, name="pause"),
    path("<int:pk>/ativar/", views.set_active, {"active": True}, name="activate"),
    path("<int:pk>/excluir/", views.AlertDeleteView.as_view(), name="delete"),
]
