from django import forms
from django.utils.translation import gettext_lazy as _

from .models import AlertMatch, Delivery


class HistoryFilters(forms.Form):
    q = forms.CharField(
        required=False, max_length=120, label=_("Pesquisar"),
        widget=forms.SearchInput(attrs={"placeholder": _("Alerta, fonte ou nº da publicação")}),
    )
    period = forms.ChoiceField(
        required=False, label=_("Período"),
        choices=(("", _("Todo o histórico")), ("7", _("Últimos 7 dias")), ("30", _("Últimos 30 dias"))),
    )
    status = forms.ChoiceField(
        required=False, label=_("Estado"), choices=(("", _("Todos os estados")), *Delivery.Status.choices),
    )
    source = forms.ChoiceField(required=False, label=_("Fonte"))
    alert = forms.ChoiceField(required=False, label=_("Nome do alerta"))

    def __init__(self, *args, history, **kwargs):
        super().__init__(*args, **kwargs)
        sources = history.order_by("publication__source__name", "publication__source_id").values_list(
            "publication__source_id", "publication__source__name",
        ).distinct()
        names = AlertMatch.objects.filter(delivery__in=history).order_by("name").values_list(
            "name", flat=True,
        ).distinct()
        self.fields["source"].choices = [("", _("Todas as fontes")), *sources]
        self.fields["alert"].choices = [("", _("Todos os alertas")), *((name, name) for name in names)]
