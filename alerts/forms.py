from dataclasses import replace

from django import forms
from django.utils.translation import gettext_lazy as _

from monitoring.filters import parse_brl_amount

from .models import Alert

MAX_SAMPLE_LENGTH = 4000
TERM_FIELDS = ("required_terms", "alternative_terms", "excluded_terms")


class AlertForm(forms.ModelForm):
    max_price = forms.CharField(
        label=_("Preço máximo (R$)"),
        help_text=_("Opcional. Exemplo: 1.999,90"),
        required=False,
        max_length=20,
        widget=forms.TextInput(attrs={"inputmode": "decimal", "data-money": ""}),
    )
    match_mode = forms.ChoiceField(
        label=_("Modo de matching"), choices=Alert.MatchMode.choices, required=False,
        help_text=_("Flexível aceita grafias equivalentes nos termos obrigatórios e alternativos. Os negativos mantêm a comparação precisa."),
    )
    field_order = ["name", "required_terms", "alternative_terms", "excluded_terms", "max_price", "allow_unconfirmed_price", "is_active", "match_mode"]

    class Meta:
        model = Alert
        fields = ["name", "required_terms", "alternative_terms", "excluded_terms", "allow_unconfirmed_price", "is_active", "match_mode"]
        widgets = {
            "required_terms": forms.Textarea(attrs={"rows": 3, "data-tags": ""}),
            "alternative_terms": forms.Textarea(attrs={"rows": 3, "data-tags": ""}),
            "excluded_terms": forms.Textarea(attrs={"rows": 3, "data-tags": ""}),
        }
        help_texts = {
            "required_terms": _("Todos devem aparecer. Exemplo: inverter e 220 V, como dois termos. Sem tags, separe por linha ou por |."),
            "alternative_terms": _("Ao menos um deve aparecer, se houver alternativas. Exemplos: Midea, Gree. Sem tags, separe por linha ou por |."),
            "excluded_terms": _("Qualquer um exclui a publicação. Exemplos: usado, recondicionado. Sem tags, separe por linha ou por |."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.setdefault("max_price", self.instance.max_price_display)

    def clean_match_mode(self):
        return self.cleaned_data["match_mode"] or self.initial.get("match_mode") or self.instance.match_mode

    def clean_allow_unconfirmed_price(self):
        name = self.add_prefix("allow_unconfirmed_price")
        if name in self.data and str(self.data[name]).lower() not in {"on", "true", "false"}:
            raise forms.ValidationError(_("Escolha se deseja aceitar ofertas sem preço confirmado."))
        return self.cleaned_data["allow_unconfirmed_price"]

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


class AlertTestRulesForm(AlertForm):
    """Validate the editor rules without requiring a name or saving an alert."""

    class Meta(AlertForm.Meta):
        fields = (*TERM_FIELDS, "max_price", "match_mode", "allow_unconfirmed_price")

    def to_filter(self):
        return replace(self.instance.to_filter(), max_price_cents=self.cleaned_data["max_price"])


class PublicationSampleForm(forms.Form):
    sample = forms.CharField(max_length=MAX_SAMPLE_LENGTH, strip=False)

    def clean_sample(self):
        text = self.cleaned_data["sample"]
        if not text.strip():
            raise forms.ValidationError(_("Cole o texto de uma publicação para testar."))
        return text
