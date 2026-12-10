from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from monitoring.filters import DealFilter, format_brl, normalize, parse_terms


class Alert(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(_("Nome"), max_length=120)
    required_terms = models.TextField(_("Termos obrigatórios"), max_length=2000, blank=True)
    alternative_terms = models.TextField(_("Termos alternativos"), max_length=2000, blank=True)
    excluded_terms = models.TextField(_("Termos negativos"), max_length=2000, blank=True)
    max_price_cents = models.PositiveBigIntegerField(null=True, blank=True)
    is_active = models.BooleanField(_("Ativo"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]

    def __str__(self):
        return self.name

    def to_filter(self):
        return DealFilter(
            required=parse_terms(self.required_terms.replace("\n", "|")),
            alternatives=parse_terms(self.alternative_terms.replace("\n", "|")),
            excluded=parse_terms(self.excluded_terms.replace("\n", "|")),
            max_price_cents=self.max_price_cents,
        )

    def clean(self):
        deal_filter = self.to_filter()
        if not (deal_filter.required or deal_filter.alternatives):
            raise ValidationError(_("Informe pelo menos um termo obrigatório ou alternativo."))

    @property
    def rule_terms(self):
        groups = {}
        for label in ("required", "alternative", "excluded"):
            terms = {}
            value = getattr(self, f"{label}_terms")
            for item in value.replace("\n", "|").split("|"):
                if normalized := normalize(item):
                    terms.setdefault(normalized, item.strip())
            groups[label] = tuple(terms.values())
        return groups

    @property
    def max_price_display(self):
        return format_brl(self.max_price_cents)
