from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from config.fragments import wants_fragment

from .history import owned_history
from .models import Delivery, PublicationPhoto
from .private_media import MediaError, read_photo


def _visible_photos(user):
    return owned_history(user, timezone.now()).filter(
        hidden_at__isnull=True, publication__photo__state=PublicationPhoto.State.READY,
        publication__source__is_active=True, publication__source__is_authorized=True,
        publication__source__media_storage=True, publication__source__media_history=True,
        publication__source__media_unprotected=True,
        publication__photo__source_revision=F("publication__source__media_revision"),
    ).exclude(status=Delivery.Status.SUPPRESSED)


@login_required
@never_cache
@require_safe
def history_photo(request, pk):
    delivery = get_object_or_404(_visible_photos(request.user).select_related("publication__photo"), pk=pk)
    photo = delivery.publication.photo
    try:
        image = read_photo(photo.key, byte_size=photo.byte_size, digest=photo.digest)
    except (OSError, MediaError):
        return redirect(static("discovery/history-placeholder.svg"))
    # Check again after reading in case the permissions or the user's history changed.
    get_object_or_404(
        _visible_photos(request.user).only("pk"), pk=pk,
        publication__photo__pk=photo.pk, publication__photo__digest=photo.digest,
    )
    response = HttpResponse(image, content_type="image/jpeg")
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@never_cache
@require_safe
def enlarge_photo(request, pk):
    delivery = get_object_or_404(_visible_photos(request.user).select_related("publication"), pk=pk)
    template = "monitoring/photo_content.html" if wants_fragment(request, "dialog") else "monitoring/photo.html"
    return render(request, template, {"delivery": delivery})
