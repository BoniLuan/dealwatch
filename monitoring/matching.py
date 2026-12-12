"""Share offer association and the price-cap policy between the worker and tester."""
from dataclasses import dataclass, replace

from .filters import MatchText, prepare_match_text
from .prices import Offer, PriceDecision, interpret_offers


@dataclass(frozen=True, slots=True)
class OfferMatches:
    text: MatchText
    offers: tuple[Offer, ...]
    prepared_blocks: tuple[MatchText, ...]

    @classmethod
    def prepare(cls, text, *, flexible):
        prepared = prepare_match_text(text, flexible=flexible)
        offers = interpret_offers(text)
        # Filtered link and footer text cannot supply positive terms for the offer.
        blocks = ()
        if len(offers) > 1 or offers[0].text != text:
            blocks = tuple(prepare_match_text(offer.text, flexible=flexible) for offer in offers)
        return cls(prepared, offers, blocks)

    def select(self, rule):
        if not self.prepared_blocks:
            return self.offers[0], self.offers[0].price
        selected = None
        for offer, text in zip(self.offers, self.prepared_blocks, strict=True):
            if rule.matches_terms(text, check_negatives=False):
                if selected is not None:
                    return selected, PriceDecision("ambiguous", reason="multiple_products")
                selected = offer
        if selected is None:
            return None, PriceDecision("ambiguous", reason="unassociated_product")
        return selected, selected.price

    def match(self, rule):
        if not rule.matches_terms(self.text):
            return None
        offer, decision = self.select(rule)
        if offer is None or rule.check_price(decision.cents) is False:
            return None
        if rule.max_price_cents is not None and decision.cents is None:
            return replace(decision, cap_unverified=True)
        return decision


def evaluate_offer(rule, text):
    prepared = OfferMatches.prepare(text, flexible=rule.is_flexible)
    offer, decision = prepared.select(rule)
    evaluation = rule.evaluate(offer.text if offer else text, decision.cents)
    if prepared.prepared_blocks:
        global_terms = rule.evaluate(text, decision.cents)
        evaluation = replace(evaluation, associated=offer is not None, excluded=global_terms.excluded,
                             negative_matches=global_terms.negative_matches)
    return evaluation, decision
