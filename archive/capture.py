"""Phone capture sessions and the captures taken through them.

Every state change is a conditional queryset update, as with photo uploads, so
concurrent requests cannot apply conflicting transitions. A session that is
disconnected, denied or ended is final and is never reconnected.
"""

import logging
import os
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.core.files import File
from django.db import IntegrityError, transaction
from django.db.models import F
from django.db.models.functions import Mod
from django.urls import reverse
from django.utils import timezone

from .models import Capture, CaptureSession, capture_file_name
from .photos import _extension, stage_photo
from .rotation import RotationError, rotate_file

logger = logging.getLogger(__name__)

WAITING_EXPIRY = timedelta(minutes=15)
PHONE_TIMEOUT = timedelta(seconds=15)
REQUESTED_TIMEOUT = timedelta(seconds=30)
# Allows for slow Wi-Fi uploads of full-resolution photos.
TAKING_TIMEOUT = timedelta(seconds=180)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MAX_USER_AGENT = 300
MAX_CAMERA_INFO_BYTES = 20_000
LIVE_STATUSES = (
    Capture.Status.REQUESTED,
    Capture.Status.TAKING,
    Capture.Status.RECEIVED,
    Capture.Status.FAILED,
)


class CaptureError(Exception):
    """A request conflicts with the current state; the message is safe to show."""


def _stale_message(status):
    if status == Capture.Status.REQUESTED:
        return "The phone did not respond. Check that it is awake and connected."
    return "The phone did not finish sending the photo in time."


def _fail_captures(captures, message):
    return captures.filter(
        status__in=[Capture.Status.REQUESTED, Capture.Status.TAKING]
    ).update(status=Capture.Status.FAILED, error=message)


def _finish(session, status, message):
    """Move an active session to a final status and fail its outstanding capture."""
    now = timezone.now()
    changed = CaptureSession.objects.filter(
        pk=session.pk, status__in=CaptureSession.ACTIVE_STATUSES
    ).update(status=status, ended_at=now)
    _fail_captures(Capture.objects.filter(session=session), message)
    return bool(changed)


def start_session():
    """End any active session and create a new waiting one."""
    with transaction.atomic():
        now = timezone.now()
        active = CaptureSession.objects.filter(
            status__in=CaptureSession.ACTIVE_STATUSES
        )
        ids = list(active.values_list("pk", flat=True))
        active.update(status=CaptureSession.Status.ENDED, ended_at=now)
        _fail_captures(
            Capture.objects.filter(session_id__in=ids),
            "The session was ended before the photo arrived.",
        )
        _discard_test_captures()
        return CaptureSession.objects.create()


def refresh_session(session):
    """Apply timeouts, persist them, and return the session with fresh state."""
    now = timezone.now()
    Status = CaptureSession.Status
    CaptureSession.objects.filter(
        pk=session.pk,
        status=Status.WAITING,
        created_at__lt=now - WAITING_EXPIRY,
    ).update(status=Status.ENDED, ended_at=now)
    stale_phone = CaptureSession.objects.filter(
        pk=session.pk,
        status=Status.CONNECTED,
        phone_last_seen__lt=now - PHONE_TIMEOUT,
    ).update(status=Status.DISCONNECTED, ended_at=now)
    session.refresh_from_db()
    captures = Capture.objects.filter(session=session)
    if session.status in CaptureSession.FINAL_STATUSES:
        _fail_captures(captures, "The phone disconnected before the photo arrived.")
    else:
        for status, limit in (
            (Capture.Status.REQUESTED, REQUESTED_TIMEOUT),
            (Capture.Status.TAKING, TAKING_TIMEOUT),
        ):
            captures.filter(status=status, requested_at__lt=now - limit).update(
                status=Capture.Status.FAILED, error=_stale_message(status)
            )
    if stale_phone:
        logger.info("Capture session %s lost its phone", session.pk)
    return session


def current_session():
    """The most recent session, refreshed, or None."""
    session = CaptureSession.objects.first()
    return refresh_session(session) if session else None


def join(session, user_agent):
    """A phone asks to join. Returns its new phone token, or None if taken."""
    token = secrets.token_urlsafe(32)
    changed = CaptureSession.objects.filter(
        pk=session.pk, status=CaptureSession.Status.WAITING
    ).update(
        status=CaptureSession.Status.JOIN_REQUESTED,
        phone_token=token,
        phone_user_agent=user_agent[:MAX_USER_AGENT],
    )
    return token if changed else None


def approve(session):
    return bool(
        CaptureSession.objects.filter(
            pk=session.pk, status=CaptureSession.Status.JOIN_REQUESTED
        ).update(status=CaptureSession.Status.CONNECTED, phone_last_seen=timezone.now())
    )


def deny(session):
    changed = CaptureSession.objects.filter(
        pk=session.pk, status=CaptureSession.Status.JOIN_REQUESTED
    ).update(status=CaptureSession.Status.DENIED, ended_at=timezone.now())
    return bool(changed)


def end(session):
    return _finish(
        session,
        CaptureSession.Status.ENDED,
        "The session was ended before the photo arrived.",
    )


def touch(session):
    CaptureSession.objects.filter(
        pk=session.pk, status=CaptureSession.Status.CONNECTED
    ).update(phone_last_seen=timezone.now())


def update_camera(session, info=None, error=None, lock_status=None):
    changes = {}
    if error is not None:
        changes["camera_error"] = error[:1000]
    if info is not None:
        changes["camera_info"] = info
    if lock_status is not None:
        changes["camera_lock_status"] = lock_status
    if changes:
        CaptureSession.objects.filter(
            pk=session.pk, status=CaptureSession.Status.CONNECTED
        ).update(**changes)


def set_camera_lock(session, locked):
    """Ask the phone to hold (or release) its exposure and white balance."""
    return bool(
        CaptureSession.objects.filter(
            pk=session.pk, status=CaptureSession.Status.CONNECTED
        ).update(camera_lock=locked, camera_lock_request=F("camera_lock_request") + 1)
    )


def session_for_phone_token(token):
    """The session this phone token belongs to, or None."""
    if not token:
        return None
    session = CaptureSession.objects.filter(phone_token=token).first()
    if session and secrets.compare_digest(session.phone_token, token):
        return session
    return None


def outstanding_capture(session):
    return Capture.objects.filter(
        session=session,
        status__in=[Capture.Status.REQUESTED, Capture.Status.TAKING],
    ).first()


def latest_capture(item):
    """The item's newest capture if it is in progress, awaiting review or failed."""
    capture = item.captures.first()
    return capture if capture and capture.status in LIVE_STATUSES else None


def latest_test_capture():
    """The newest test photo if it is in progress, awaiting a look or failed."""
    capture = Capture.objects.filter(item__isnull=True).first()
    return capture if capture and capture.status in LIVE_STATUSES else None


def _connected_session():
    session = current_session()
    if session is None or session.status != CaptureSession.Status.CONNECTED:
        raise CaptureError("The phone is not connected.")
    if outstanding_capture(session):
        raise CaptureError("The phone is already taking a photo.")
    return session


def _discard_test_captures():
    """Discard received test photos and delete their files after commit."""
    old = list(
        Capture.objects.filter(item__isnull=True, status=Capture.Status.RECEIVED)
    )
    Capture.objects.filter(pk__in=[capture.pk for capture in old]).update(
        status=Capture.Status.DISCARDED
    )
    for capture in old:
        transaction.on_commit(lambda capture=capture: delete_capture_file(capture))


def request_test_capture():
    """Ask the connected phone for a test photo, replacing any earlier one."""
    session = _connected_session()
    with transaction.atomic():
        _discard_test_captures()
        try:
            with transaction.atomic():
                return Capture.objects.create(
                    session=session, item=None, requested_at=timezone.now()
                )
        except IntegrityError:
            raise CaptureError("Another photo is already in progress.")


def request_capture(item):
    """Ask the connected phone for a photo of this item."""
    session = _connected_session()
    if item.captures.filter(status=Capture.Status.RECEIVED).exists():
        raise CaptureError(
            "This item has a photo waiting for review. Upload, retake or discard it."
        )
    try:
        with transaction.atomic():
            return Capture.objects.create(
                session=session, item=item, requested_at=timezone.now()
            )
    except IntegrityError:
        raise CaptureError("Another photo is already in progress.")


def start_taking(capture):
    return bool(
        Capture.objects.filter(pk=capture.pk, status=Capture.Status.REQUESTED).update(
            status=Capture.Status.TAKING
        )
    )


def fail(capture, message):
    return bool(_fail_captures(Capture.objects.filter(pk=capture.pk), message[:1000]))


def _staging_path(name):
    return Path(settings.HEIRLOOM_STAGING_DIR) / name


def staged_file_version(capture):
    """Changes whenever the capture's staged file is rewritten."""
    # Rotation replaces the file, so the inode changes even within one mtime tick.
    stat = _staging_path(capture.file.name).stat()
    return f"{stat.st_ino}-{stat.st_mtime_ns}"


def delete_capture_file(capture):
    """Remove the capture's image from staging and clear the field."""
    name = Capture.objects.filter(pk=capture.pk).values_list("file", flat=True).first()
    if name:
        _staging_path(name).unlink(missing_ok=True)
        Capture.objects.filter(pk=capture.pk).update(file="")


def receive(capture, uploaded_file, width, height, method):
    """Store the phone's image and mark the capture received (idempotent)."""
    content_type = (getattr(uploaded_file, "content_type", "") or "").lower()
    if not content_type.startswith("image/"):
        raise CaptureError("Only images can be received.")
    capture.refresh_from_db()
    if capture.status == Capture.Status.RECEIVED:
        return capture
    if capture.status != Capture.Status.TAKING:
        raise CaptureError("This photo is no longer expected.")

    name = capture_file_name(capture.pk, _extension(uploaded_file.name, content_type))
    final_path = _staging_path(name)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with tempfile.NamedTemporaryFile(
        dir=final_path.parent, prefix=".tmp-", delete=False
    ) as tmp:
        try:
            for chunk in uploaded_file.chunks():
                size += len(chunk)
                tmp.write(chunk)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            os.unlink(tmp.name)
            raise
    if size == 0:
        os.unlink(tmp.name)
        raise CaptureError("The photo was empty.")
    rotation = 0
    if capture.item_id:
        rotation = _apply_rotation(Path(tmp.name), content_type, remembered_rotation())
        if rotation:
            size = os.stat(tmp.name).st_size
            if rotation % 2:
                width, height = height, width
    os.replace(tmp.name, final_path)

    changed = Capture.objects.filter(
        pk=capture.pk, status=Capture.Status.TAKING
    ).update(
        status=Capture.Status.RECEIVED,
        file=name,
        content_type=content_type[:100],
        size=size,
        width=width,
        height=height,
        method=method,
        rotation=rotation,
        error="",
        received_at=timezone.now(),
    )
    if not changed:
        final_path.unlink(missing_ok=True)
        raise CaptureError("This photo is no longer expected.")
    capture.refresh_from_db()
    return capture


def remembered_rotation():
    """The rotation the operator left on the most recent item photo."""
    rotation = (
        Capture.objects.filter(item__isnull=False, received_at__isnull=False)
        .order_by("-received_at")
        .values_list("rotation", flat=True)
        .first()
    )
    return rotation or 0


def _apply_rotation(path, content_type, turns):
    """Rotate a new file by quarter turns; returns the turns actually applied."""
    if not turns:
        return 0
    try:
        if turns == 3:
            rotate_file(path, content_type, clockwise=False)
        else:
            for _ in range(turns):
                rotate_file(path, content_type, clockwise=True)
    except RotationError as error:
        # A file that cannot be rotated is kept as the phone sent it.
        logger.warning("Could not apply the remembered rotation: %s", error)
        return 0
    return turns


def _photo_filename(capture):
    ext = _extension("", capture.content_type)
    return f"{capture.item_id:05d}-capture{ext}"


def accept(capture, title=""):
    """Turn a received capture into a pending Photo. Repeating returns the same one."""
    if capture.item_id is None:
        raise CaptureError("Test photos cannot be uploaded.")
    with transaction.atomic():
        claimed = Capture.objects.filter(
            pk=capture.pk, status=Capture.Status.RECEIVED
        ).update(status=Capture.Status.ACCEPTED)
        capture.refresh_from_db()
        if not claimed:
            if capture.status == Capture.Status.ACCEPTED and capture.photo_id:
                return capture.photo
            raise CaptureError("This photo is not waiting for review.")
        path = _staging_path(capture.file.name)
        if not path.is_file():
            raise CaptureError("The received photo file is missing.")
        with open(path, "rb") as handle:
            upload = File(handle, name=_photo_filename(capture))
            upload.content_type = capture.content_type
            photo = stage_photo(capture.item, upload, title=title)
        try:
            Capture.objects.filter(pk=capture.pk).update(photo=photo)
        except BaseException:
            _staging_path(photo.staged_file.name).unlink(missing_ok=True)
            raise
        transaction.on_commit(lambda: delete_capture_file(capture))
    return photo


def rotate(capture, clockwise=True):
    """Turn a received capture a quarter turn before it is accepted.

    The capture's total rotation is remembered and applied to the next photo.
    """
    # The transaction holds SQLite's write lock, so accept, discard and other
    # rotations cannot run against the file at the same time.
    with transaction.atomic():
        changed = Capture.objects.filter(
            pk=capture.pk, status=Capture.Status.RECEIVED
        ).update(
            width=F("height"),
            height=F("width"),
            rotation=Mod(F("rotation") + (1 if clockwise else 3), 4),
        )
        if not changed:
            raise CaptureError("This photo is not waiting for review.")
        capture.refresh_from_db()
        path = _staging_path(capture.file.name) if capture.file else None
        if path is None or not path.is_file():
            raise CaptureError("The received photo file is missing.")
        try:
            rotate_file(path, capture.content_type, clockwise=clockwise)
        except RotationError as error:
            raise CaptureError(str(error)) from error
        capture.size = path.stat().st_size
        Capture.objects.filter(pk=capture.pk).update(size=capture.size)
    return capture


def discard(capture):
    """Discard a received capture and delete its file."""
    changed = Capture.objects.filter(
        pk=capture.pk, status=Capture.Status.RECEIVED
    ).update(status=Capture.Status.DISCARDED)
    if not changed:
        raise CaptureError("This photo is not waiting for review.")
    delete_capture_file(capture)


def retake(capture):
    """Discard a received capture and request a replacement in one transaction."""
    with transaction.atomic():
        changed = Capture.objects.filter(
            pk=capture.pk, status=Capture.Status.RECEIVED
        ).update(status=Capture.Status.DISCARDED)
        if not changed:
            raise CaptureError("This photo is not waiting for review.")
        if capture.item_id is None:
            new = request_test_capture()
        else:
            new = request_capture(capture.item)
        transaction.on_commit(lambda: delete_capture_file(capture))
    return new


def join_url(request, session):
    """The address the phone opens, and whether it can only work on the laptop."""
    base = settings.HEIRLOOM_PHONE_BASE_URL
    if not base:
        base = f"{request.scheme}://{request.get_host()}"
    path = reverse("archive:phone_page", args=[session.join_token])
    return base + path, urlsplit(base).hostname in LOCAL_HOSTS
