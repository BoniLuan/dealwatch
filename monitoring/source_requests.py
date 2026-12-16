"""Bounded intake and administrative decisions for public Telegram channels."""

import re
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .models import SourceProposal, SourceRequest, TelegramSource
from .policy import RETENTION

PUBLIC_CHANNEL = re.compile(r"(?:@(?P<handle>[A-Za-z][A-Za-z0-9_]{3,31})|(?:https://)?t\.me/(?P<path>[A-Za-z][A-Za-z0-9_]{3,31})/?)", re.ASCII | re.IGNORECASE)
RESERVED = {"joinchat", "share", "proxy", "socks", "login", "addstickers", "addemoji", "boost", "invoice", "giftcode", "confirmphone", "setlanguage"}
MAX_INPUT = 128
DAILY_LIMIT = 3
USER_PENDING_LIMIT = 5
GLOBAL_PENDING_LIMIT = 100
GLOBAL_REQUEST_LIMIT = 1000
REJECTED_COOLDOWN = timedelta(days=30)
VALIDATION_LIFETIME = timedelta(hours=24)
PENDING = SourceProposal.Status.PENDING


def normalize_channel(value):
    match = PUBLIC_CHANNEL.fullmatch(value.strip()) if len(value) <= MAX_INPUT else None
    if match:
        handle = (match["handle"] or match["path"]).lower()
        if handle not in RESERVED:
            return "@" + handle
    raise ValidationError(_("Informe um canal público, como @canal ou https://t.me/canal."))


@transaction.atomic
def request_source(user, value, now):
    identifier = normalize_channel(value)
    personal = SourceRequest.objects.filter(user=user)
    pending = SourceProposal.objects.filter(status=PENDING)
    existing = pending.filter(identifier=identifier).first()
    if (existing and personal.filter(proposal=existing).exists()) or personal.filter(
        proposal__identifier=identifier, proposal__status=SourceProposal.Status.APPROVED,
    ).exists():
        return False
    if personal.filter(
        proposal__identifier=identifier, proposal__status=SourceProposal.Status.REJECTED,
        proposal__decided_at__gt=now - REJECTED_COOLDOWN,
    ).exists():
        raise ValidationError(_("Aguarde 30 dias após a rejeição para solicitar esse canal novamente."))
    if TelegramSource.objects.filter(
        Q(identifier=identifier) | Q(public_username__iexact=identifier[1:]), is_active=True,
        is_authorized=True, public_audience=True,
    ).exists():
        raise ValidationError(_("Esse canal já está disponível em Minhas fontes."))
    if personal.filter(created_at__gt=now - timedelta(days=1)).count() >= DAILY_LIMIT:
        raise ValidationError(_("Você pode enviar até três solicitações a cada 24 horas."))
    if personal.filter(proposal__status=PENDING).count() >= USER_PENDING_LIMIT:
        raise ValidationError(_("Você pode ter até cinco solicitações pendentes."))
    if SourceRequest.objects.count() >= GLOBAL_REQUEST_LIMIT or (
        existing is None and (pending.count() >= GLOBAL_PENDING_LIMIT
                              or SourceProposal.objects.count() >= GLOBAL_REQUEST_LIMIT)
    ):
        raise ValidationError(_("A fila de solicitações está cheia. Tente novamente mais tarde."))
    proposal = existing or SourceProposal.objects.create(identifier=identifier)
    SourceRequest.objects.create(proposal=proposal, user=user)
    return True


def validation_fresh(obj, now):
    return (
        obj.validation_result == "ok" and obj.validated_at is not None
        and obj.validated_at >= now - VALIDATION_LIFETIME and obj.validation_requested_at is None
    )


def approval_error(proposal, now):
    if not validation_fresh(proposal, now) or not proposal.validated_peer_id:
        return _("Valide o canal pelo coletor antes de aprovar.")
    if TelegramSource.objects.filter(
        Q(identifier=proposal.identifier) | Q(peer_id=proposal.validated_peer_id)
    ).exclude(identifier=proposal.identifier, peer_id=proposal.validated_peer_id).exists():
        return _("Existe uma fonte com esse identificador ou identidade. Confira o cadastro existente.")
    return None


def queue_validation(obj, now):
    obj.validation_requested_at = now
    obj.validation_result = ""
    obj.validated_at = None
    obj.save(update_fields=["validation_requested_at", "validation_result", "validated_at"])


@transaction.atomic
def decide_source(proposal, user, decision, reason, now):
    proposal = SourceProposal.objects.get(pk=proposal.pk, status=PENDING)
    if decision == "validate":
        queue_validation(proposal, now)
        return
    if decision == "approve":
        if error := approval_error(proposal, now):
            raise ValidationError(error)
        TelegramSource.objects.get_or_create(
            identifier=proposal.identifier,
            defaults={
                "name": proposal.identifier, "is_active": False, "is_authorized": False,
                "peer_id": proposal.validated_peer_id, "validated_at": proposal.validated_at,
                "validation_result": "ok",
            },
        )
        proposal.status = SourceProposal.Status.APPROVED
    else:
        proposal.status = SourceProposal.Status.REJECTED
    proposal.reason = reason
    proposal.decided_at = now
    proposal.decided_by = user
    proposal.validation_requested_at = None
    proposal.notice_pending = False
    proposal.save(update_fields=[
        "status", "reason", "decided_at", "decided_by", "validation_requested_at", "notice_pending",
    ])


def prune_requests(now):
    boundary = now - RETENTION
    old = SourceProposal.objects.filter(
        Q(decided_at__lt=boundary) | Q(status=PENDING, created_at__lt=boundary),
    ).order_by("pk").values_list("pk", flat=True)[:25]
    ids = list(old)
    if ids:
        SourceProposal.objects.filter(pk__in=ids).filter(
            Q(decided_at__lt=boundary) | Q(status=PENDING, created_at__lt=boundary),
        ).delete()
