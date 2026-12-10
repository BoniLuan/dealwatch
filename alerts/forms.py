from django import forms
from django.utils.translation import gettext_lazy as _

from monitoring.filters import parse_brl_amount

from .models import Alert


class AlertForm(forms.ModelForm):
    max_price = forms.CharField(
        label=_("Preço máximo (R$)"),
        help_text=_("Opcional. Exemplo: 1.999,90"),
        required=False,
        max_length=20,
        widget=forms.TextInput(attrs={"inputmode": "decimal"}),
    )
    field_order = ["name", "required_terms", "alternative_terms", "excluded_terms", "max_price", "is_active"]

    class Meta:
        model = Alert
        fields = ["name", "required_terms", "alternative_terms", "excluded_terms", "is_active"]
        widgets = {
            "required_terms": forms.Textarea(attrs={"rows": 3}),
            "alternative_terms": forms.Textarea(attrs={"rows": 3}),
            "excluded_terms": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "required_terms": _("Todos devem aparecer. Separe os termos por linha ou por |."),
            "alternative_terms": _("Ao menos um deve aparecer, se preenchido. Separe por linha ou por |."),
            "excluded_terms": _("Qualquer um deles exclui a publicação. Separe por linha ou por |."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("max_price", self.instance.max_price_display)

    def clean_max_price(self):
        amount = self.cleaned_data["max_price"]
        if not amount:
            return None
        try:
            return parse_brl_amount(amount)
        except ValueError:
            raise forms.ValidationError(_("Informe um valor válido em reais, como 1.999,90.")) from None

    def save(self, commit=True):
        self.instance.max_price_cents = self.cleaned_data["max_price"]
        return super().save(commit=commit)
