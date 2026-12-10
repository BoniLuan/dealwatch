from django.urls import path

from . import views

app_name = "alerts"

urlpatterns = [
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("novo/", views.AlertCreateView.as_view(), name="create"),
    path("<int:pk>/duplicar/", views.AlertCreateView.as_view(), name="duplicate"),
    path("<int:pk>/editar/", views.AlertUpdateView.as_view(), name="edit"),
    path("<int:pk>/pausar/", views.set_active, {"active": False}, name="pause"),
    path("<int:pk>/ativar/", views.set_active, {"active": True}, name="activate"),
    path("<int:pk>/excluir/", views.AlertDeleteView.as_view(), name="delete"),
]
