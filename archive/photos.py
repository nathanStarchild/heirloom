"""Staging and uploading of photographs.

Photos are written to the local staging directory first and uploaded to Google
Drive afterwards. A photo is only marked uploaded after Drive confirms the
checksum and size; only then is the staged copy deleted.
"""

import hashlib
import logging
import mimetypes
import os
import re
import tempfile
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F, Max, Q
from django.utils import timezone

from .drive import (
    DriveNotConfigured,
    HttpError,
    RefreshError,
    TransportError,
    get_drive_client,
)
from .models import Capture, Item, Photo

logger = logging.getLogger(__name__)

STALE_UPLOAD_MINUTES = 15
MAX_NAME_LENGTH = 150
CONTROL_OR_SLASH = re.compile(r"[\x00-\x1f\x7f/\\]")
DRIVE_ERRORS = (DriveNotConfigured, HttpError, RefreshError, TransportError, OSError)


class PhotoStagingError(ValueError):
    """The uploaded file cannot be staged; the message is safe to show."""


class PhotoDeleteError(Exception):
    """The photo cannot be deleted right now; the message is safe to show."""


def _extension(filename, content_type=""):
    suffix = re.sub(r"[^a-z0-9.]", "", Path(filename or "").suffix.lower())
    if len(suffix) < 2 or len(suffix) > 10:
        suffix = mimetypes.guess_extension(content_type) or ""
    return suffix


def stage_photo(item, uploaded_file, title=""):
    """Save an uploaded image to the staging directory and create a pending Photo."""
    content_type = (getattr(uploaded_file, "content_type", "") or "").lower()
    if not content_type.startswith("image/"):
        raise PhotoStagingError(
            f"{uploaded_file.name} is not an image (type {content_type or 'unknown'})."
        )
    staging_dir = Path(settings.HEIRLOOM_STAGING_DIR)
    staging_dir.mkdir(parents=True, exist_ok=True)

    photo = Photo(
        item=item,
        title=title,
        original_filename=(uploaded_file.name or "")[:255],
        content_type=content_type[:100],
    )
    name = f"{photo.upload_id}{_extension(uploaded_file.name, content_type)}"
    final_path = staging_dir / name

    digest = hashlib.md5()
    size = 0
    with tempfile.NamedTemporaryFile(
        dir=staging_dir, prefix=".tmp-", delete=False
    ) as tmp:
        try:
            for chunk in uploaded_file.chunks():
                digest.update(chunk)
                size += len(chunk)
                tmp.write(chunk)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            os.unlink(tmp.name)
            raise
    if size == 0:
        os.unlink(tmp.name)
        raise PhotoStagingError(f"{uploaded_file.name} is empty.")
    os.replace(tmp.name, final_path)

    photo.size = size
    photo.md5 = digest.hexdigest()
    photo.staged_file = name
    try:
        with transaction.atomic():
            highest = Photo.objects.filter(item=item).aggregate(m=Max("order"))["m"]
            photo.order = 0 if highest is None else highest + 1
            photo.save()
    except BaseException:
        final_path.unlink(missing_ok=True)
        raise
    return photo


def _clean(text):
    return CONTROL_OR_SLASH.sub("-", text).strip()


def _folder_name(item):
    return _clean(f"{item.pk:05d} {item.title}")[:MAX_NAME_LENGTH]


def _file_name(item, photo):
    ext = _extension(photo.original_filename, photo.content_type)
    prefix = f"{item.pk:05d}-{photo.order:02d} "
    title = _clean(item.title)[: max(0, MAX_NAME_LENGTH - len(prefix) - len(ext))]
    return f"{prefix}{title}{ext}".strip()


def pending_photos():
    """Photos that still need uploading, in item then photo order."""
    stale = timezone.now() - timedelta(minutes=STALE_UPLOAD_MINUTES)
    return Photo.objects.filter(
        Q(status__in=[Photo.Status.PENDING, Photo.Status.FAILED])
        | Q(status=Photo.Status.UPLOADING, upload_started_at__lt=stale)
    ).order_by("item_id", "order", "id")


def _claim(photo):
    """Mark the photo uploading. Only one caller can win; others get False."""
    now = timezone.now()
    stale = now - timedelta(minutes=STALE_UPLOAD_MINUTES)
    claimed = (
        Photo.objects.filter(pk=photo.pk)
        .filter(
            Q(status__in=[Photo.Status.PENDING, Photo.Status.FAILED])
            | Q(status=Photo.Status.UPLOADING, upload_started_at__lt=stale)
        )
        .update(
            status=Photo.Status.UPLOADING,
            upload_started_at=now,
            upload_attempts=F("upload_attempts") + 1,
            upload_error="",
        )
    )
    return bool(claimed)


def _fail(photo, message, forget_drive_file=False):
    changes = {"status": Photo.Status.FAILED, "upload_error": message}
    if forget_drive_file:
        changes["drive_file_id"] = ""
    Photo.objects.filter(pk=photo.pk, status=Photo.Status.UPLOADING).update(**changes)


def _ensure_item_folder(item, client):
    # Conditional updates skip Item.save(): they touch no date fields, so the
    # derived date bounds cannot go stale, and concurrent requests cannot
    # overwrite each other's folder ID.
    if not item.drive_folder_id:
        Item.objects.filter(pk=item.pk, drive_folder_id="").update(
            drive_folder_id=client.generate_id()
        )
        item.refresh_from_db(fields=["drive_folder_id"])
    if client.get_file(item.drive_folder_id) is None:
        root_id = settings.GOOGLE_DRIVE["folder_id"]
        if not root_id:
            raise DriveNotConfigured(
                "Google Drive is not configured: GOOGLE_DRIVE_FOLDER_ID is not set."
            )
        client.create_folder(item.drive_folder_id, _folder_name(item), root_id)


def _ensure_file_id(photo, client):
    if not photo.drive_file_id:
        Photo.objects.filter(pk=photo.pk, drive_file_id="").update(
            drive_file_id=client.generate_id()
        )
        photo.refresh_from_db(fields=["drive_file_id"])


def _describe_error(error, action="uploading"):
    if isinstance(error, DriveNotConfigured):
        return str(error)
    if isinstance(error, RefreshError):
        return (
            "Google rejected the stored credentials. Run "
            "`python manage.py drive_authorize` again."
        )
    if isinstance(error, HttpError):
        status = getattr(error.resp, "status", "unknown")
        return f"Google Drive returned an error (HTTP {status}). Try again later."
    if isinstance(error, (TransportError, OSError)):
        return "Could not reach Google Drive. Check the connection and retry."
    return f"Unexpected error while {action}; see the server log."


def delete_photo(photo, client=None):
    """Remove a photo from its item. A copy in Drive is moved to Drive's trash.

    Deleting a photo that is already gone does nothing. If Drive cannot be
    reached the photo is kept and the error propagates.
    """
    stale = timezone.now() - timedelta(minutes=STALE_UPLOAD_MINUTES)
    # The transaction holds SQLite's write lock, so an upload cannot claim the
    # photo while its Drive copy is being trashed.
    with transaction.atomic():
        photo = Photo.objects.filter(pk=photo.pk).first()
        if photo is None:
            return
        if photo.status == Photo.Status.UPLOADING and (
            photo.upload_started_at is None or photo.upload_started_at >= stale
        ):
            raise PhotoDeleteError(
                "This photo is uploading. Try again when the upload finishes."
            )
        # A failed upload may have reached Drive, so trash any known file ID.
        if photo.drive_file_id:
            (client or get_drive_client()).trash_file(photo.drive_file_id)
        Capture.objects.filter(photo=photo).delete()
        staged = Path(photo.staged_file.path) if photo.staged_file else None
        photo.delete()
        if staged is not None:
            transaction.on_commit(lambda: staged.unlink(missing_ok=True))


def upload_photo(photo, client=None):
    """Upload one staged photo to Drive in the caller's thread.

    Returns the refreshed Photo. If another caller already holds the photo, it
    is returned unchanged. Must not be called inside a transaction: the staged
    copy is deleted once the uploaded status is written.
    """
    if not _claim(photo):
        photo.refresh_from_db()
        return photo
    photo.refresh_from_db()
    try:
        _upload_claimed(photo, client or get_drive_client())
    except Exception as error:
        logger.exception("Upload of photo %s failed", photo.pk)
        _fail(photo, _describe_error(error))
    photo.refresh_from_db()
    return photo


def _upload_claimed(photo, client):
    item = photo.item
    _ensure_item_folder(item, client)
    _ensure_file_id(photo, client)

    # A previous attempt may have reached Drive even if its response was lost.
    remote = client.get_file(photo.drive_file_id)
    if remote is None:
        staged = Path(photo.staged_file.path) if photo.staged_file else None
        if staged is None or not staged.is_file():
            _fail(photo, "The staged file is missing, so the photo cannot be uploaded.")
            return
        remote = client.upload_file(
            photo.drive_file_id,
            _file_name(item, photo),
            item.drive_folder_id,
            str(staged),
            photo.content_type or "application/octet-stream",
            {
                "heirloom_item_id": str(item.pk),
                "heirloom_upload_id": str(photo.upload_id),
            },
        )

    if remote.get("trashed"):
        _fail(
            photo,
            "The file is in Google Drive's trash. Restore it from the trash, then retry.",
        )
        return
    if (
        remote.get("md5Checksum") != photo.md5
        or int(remote.get("size", -1)) != photo.size
    ):
        _fail(
            photo,
            "Google Drive's copy does not match the local file. Retry to upload again.",
            forget_drive_file=True,
        )
        return

    updated = Photo.objects.filter(pk=photo.pk, status=Photo.Status.UPLOADING).update(
        status=Photo.Status.UPLOADED,
        uploaded_at=timezone.now(),
        upload_error="",
    )
    if updated and photo.staged_file:
        path = Path(photo.staged_file.path)
        Photo.objects.filter(pk=photo.pk).update(staged_file="")
        path.unlink(missing_ok=True)
