import secrets
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models, transaction
from django.db.models import Q, Value
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone

from .dates import (
    date_range_bounds,
    format_date_range,
    validate_partial_date,
    validate_range_end,
)

DATE_PREFIXES = ("date", "associated_date")
DATE_PARTS = (
    "year",
    "month",
    "day",
    "end_year",
    "end_month",
    "end_day",
    "earliest",
    "latest",
)
DATE_FIELD_NAMES = frozenset(
    f"{prefix}_{part}" for prefix in DATE_PREFIXES for part in DATE_PARTS
)

NO_PERSON_MESSAGE = (
    "An item needs a primary person, at least one associated person, or both."
)


class PersonQuerySet(models.QuerySet):
    def search(self, query):
        """People whose names or aliases contain every word of the query."""
        people = self
        for term in query.split():
            people = people.filter(
                Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
                | Q(aliases__name__icontains=term)
            )
        return people.distinct()

    def possible_matches(self, first_name, last_name=""):
        """People who may already be the person described by these names.

        Matches the same first name with the same or an unknown last name, or
        an alias equal to the full name (or to the first name when no last
        name is given).
        """
        first_name, last_name = first_name.strip(), last_name.strip()
        full_name = f"{first_name} {last_name}".strip()
        same_name = Q(first_name__iexact=first_name)
        if last_name:
            same_name &= Q(last_name__iexact=last_name) | Q(last_name="")
        alias = Q(aliases__name__iexact=full_name)
        if not last_name:
            alias |= Q(aliases__name__iexact=first_name)
        return self.filter(same_name | alias).distinct()


class Person(models.Model):
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)

    objects = PersonQuerySet.as_manager()

    class Meta:
        ordering = ["last_name", "first_name", "id"]

    def __str__(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_absolute_url(self):
        return reverse("archive:person_detail", args=[self.pk])


class Alias(models.Model):
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="aliases")
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["name", "id"]
        verbose_name_plural = "aliases"

    def __str__(self):
        return self.name


class DocumentType(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Language(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Location(models.Model):
    """A place connected to an item, such as where a letter was sent from or to.

    Free text, so historical or uncertain place names can be entered.
    """

    name = models.CharField(max_length=200, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ItemQuerySet(models.QuerySet):
    """Refuses bulk paths that would bypass Item's date and people rules.

    Item.save() keeps date bounds current, and bulk operations skip save(), so
    they are blocked for the affected fields instead of silently leaving stale
    data. bulk_create() computes bounds for each object. Bulk creation cannot
    check the many-to-many people selection; use Item.save_with_people().
    """

    TEXT_SEARCH_LOOKUPS = (
        "title",
        "description",
        "locations__name",
        "transcription",
        "translation",
        "notes",
        "document_type__name",
        "languages__name",
        "person__first_name",
        "person__last_name",
        "person__aliases__name",
        "associated_people__first_name",
        "associated_people__last_name",
        "associated_people__aliases__name",
    )

    def search(self, query):
        """Items where every word of the query matches some text or person field."""
        items = self
        for term in query.split():
            match = Q()
            for lookup in self.TEXT_SEARCH_LOOKUPS:
                match |= Q(**{f"{lookup}__icontains": term})
            items = items.filter(match)
        return items.distinct()

    def date_overlaps(self, earliest=None, latest=None):
        """Items whose date or associated date overlaps the requested range.

        Either end may be None for an open range. Items with no date are
        excluded whenever a bound is given.
        """
        if earliest is None and latest is None:
            return self
        match = Q()
        for prefix in DATE_PREFIXES:
            part = Q()
            if earliest is not None:
                part &= Q(**{f"{prefix}_latest__gte": earliest})
            if latest is not None:
                part &= Q(**{f"{prefix}_earliest__lte": latest})
            match |= part
        return self.filter(match)

    def update(self, **kwargs):
        blocked = DATE_FIELD_NAMES.intersection(kwargs)
        if blocked:
            raise ValueError(
                f"QuerySet.update() cannot change date fields ({sorted(blocked)}); "
                "save each Item so date bounds are recomputed."
            )
        if kwargs.get("person", 0) is None or kwargs.get("person_id", 0) is None:
            raise ValueError(
                "QuerySet.update() cannot clear person; it may remove an item's "
                "last person."
            )
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        objs = list(objs)
        blocked = DATE_FIELD_NAMES.intersection(fields)
        if blocked:
            raise ValueError(
                f"bulk_update() cannot change date fields ({sorted(blocked)}); "
                "save each Item so date bounds are recomputed."
            )
        if {"person", "person_id"}.intersection(fields) and any(
            obj.person_id is None for obj in objs
        ):
            raise ValueError(
                "bulk_update() cannot clear person; it may remove an item's last "
                "person."
            )
        return super().bulk_update(objs, fields, *args, **kwargs)

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.refresh_date_bounds()
        return super().bulk_create(objs, *args, **kwargs)


class Item(models.Model):
    title = models.CharField(max_length=200)
    person = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="items",
    )
    associated_people = models.ManyToManyField(
        Person,
        through="ItemAssociatedPerson",
        blank=True,
        related_name="associated_items",
    )

    date_year = models.IntegerField(null=True, blank=True)
    date_month = models.IntegerField(null=True, blank=True)
    date_day = models.IntegerField(null=True, blank=True)
    # An optional end turns the date into a range, e.g. 1900 – 1908.
    date_end_year = models.IntegerField(null=True, blank=True)
    date_end_month = models.IntegerField(null=True, blank=True)
    date_end_day = models.IntegerField(null=True, blank=True)
    date_earliest = models.DateField(null=True, blank=True, editable=False)
    date_latest = models.DateField(null=True, blank=True, editable=False)

    associated_date_year = models.IntegerField(null=True, blank=True)
    associated_date_month = models.IntegerField(null=True, blank=True)
    associated_date_day = models.IntegerField(null=True, blank=True)
    associated_date_end_year = models.IntegerField(null=True, blank=True)
    associated_date_end_month = models.IntegerField(null=True, blank=True)
    associated_date_end_day = models.IntegerField(null=True, blank=True)
    associated_date_earliest = models.DateField(null=True, blank=True, editable=False)
    associated_date_latest = models.DateField(null=True, blank=True, editable=False)

    description = models.TextField(blank=True)
    locations = models.ManyToManyField(Location, blank=True, related_name="items")
    languages = models.ManyToManyField(Language, blank=True, related_name="items")
    transcription = models.TextField(blank=True)
    translation = models.TextField(blank=True)
    document_type = models.ForeignKey(
        DocumentType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="items",
    )
    notes = models.TextField(blank=True)
    # Set when the first photo uploads, with a conditional update that skips
    # save() (see archive.photos); never user-editable.
    drive_folder_id = models.CharField(max_length=100, blank=True, editable=False)

    objects = ItemQuerySet.as_manager()

    class Meta:
        ordering = ["title", "id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("archive:item_detail", args=[self.pk])

    @property
    def display_date(self):
        return format_date_range(*self._date_range("date"))

    @property
    def display_associated_date(self):
        return format_date_range(*self._date_range("associated_date"))

    def _date_parts(self, prefix):
        return tuple(
            getattr(self, f"{prefix}_{part}") for part in ("year", "month", "day")
        )

    def _date_range(self, prefix):
        """The (start, end) partial dates; the end is all None for a single date."""
        return self._date_parts(prefix), self._date_parts(f"{prefix}_end")

    def refresh_date_bounds(self):
        """Recompute derived bounds from components; raises ValidationError."""
        for prefix in DATE_PREFIXES:
            earliest, latest = date_range_bounds(*self._date_range(prefix))
            setattr(self, f"{prefix}_earliest", earliest)
            setattr(self, f"{prefix}_latest", latest)

    @staticmethod
    def validate_people(person, associated_people):
        if person is None and not list(associated_people):
            raise ValidationError(NO_PERSON_MESSAGE)

    def clean(self):
        super().clean()
        errors = {}
        for prefix in DATE_PREFIXES:
            start, end = self._date_range(prefix)
            try:
                validate_partial_date(*start)
            except ValidationError as error:
                errors[f"{prefix}_year"] = error
                continue
            try:
                validate_range_end(start, end)
            except ValidationError as error:
                errors[f"{prefix}_end_year"] = error
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.refresh_date_bounds()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            # A partial update must write components and bounds together.
            fields = set(update_fields)
            for prefix in DATE_PREFIXES:
                if any(f"{prefix}_{part}" in fields for part in DATE_PARTS):
                    fields.update(f"{prefix}_{part}" for part in DATE_PARTS)
            kwargs["update_fields"] = fields
        if (
            not self._state.adding
            and self.person_id is None
            and not self.associated_people.exists()
        ):
            raise ValidationError(NO_PERSON_MESSAGE)
        super().save(*args, **kwargs)

    def save_with_people(self, associated_people=()):
        """Validate and save the item and its associated people together.

        This is the supported way to create an Item or change its people. The
        whole operation is rolled back if validation or saving fails.
        """
        people = list(associated_people)
        self.validate_people(self.person, people)
        self.full_clean()
        with transaction.atomic():
            if self._state.adding:
                self.save()
                self.associated_people.add(*people)
            else:
                # Add before saving and removing so an item is never person-less.
                self.associated_people.add(*people)
                self.save()
                stale = self.associated_people.exclude(pk__in=[p.pk for p in people])
                self.associated_people.remove(*stale)

    def replace_associated_people(self, people):
        """Replace associated people, keeping the item valid.

        Use instead of associated_people.set(), which removes before adding and
        would be rejected for an item with no primary person.
        """
        people = list(people)
        self.validate_people(self.person, people)
        with transaction.atomic():
            self.associated_people.add(*people)
            stale = self.associated_people.exclude(pk__in=[p.pk for p in people])
            self.associated_people.remove(*stale)


class ItemAssociatedPerson(models.Model):
    """Through table; PROTECT stops deleting a person from silently unlinking items."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    person = models.ForeignKey(Person, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["item", "person"], name="unique_item_associated_person"
            )
        ]


@receiver(m2m_changed, sender=ItemAssociatedPerson)
def protect_last_person(sender, instance, action, reverse, pk_set, **kwargs):
    """Reject removals that would leave an item with no person at all."""
    if action not in ("pre_remove", "pre_clear"):
        return
    if reverse:
        # instance is a Person; pk_set holds item ids (None means all of them).
        items = Item.objects.filter(associated_people=instance, person__isnull=True)
        if pk_set is not None:
            items = items.filter(pk__in=pk_set)
        for item in items:
            if not item.associated_people.exclude(pk=instance.pk).exists():
                raise ValidationError(NO_PERSON_MESSAGE)
    elif instance.person_id is None:
        remaining = instance.associated_people.all()
        if pk_set is not None:
            remaining = remaining.exclude(pk__in=pk_set)
        else:
            remaining = remaining.none()
        if not remaining.exists():
            raise ValidationError(NO_PERSON_MESSAGE)


class StagingStorage(FileSystemStorage):
    """Local storage for photos awaiting upload, rooted at the staging directory.

    The location is read from settings on each use so tests can override it.
    """

    @property
    def base_location(self):
        return settings.HEIRLOOM_STAGING_DIR

    @property
    def location(self):
        return str(Path(settings.HEIRLOOM_STAGING_DIR).resolve())


def staging_storage():
    return StagingStorage()


class Photo(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UPLOADING = "uploading", "Uploading"
        UPLOADED = "uploaded", "Uploaded"
        FAILED = "failed", "Failed"

    title = models.CharField(max_length=200, blank=True)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="photos")
    order = models.PositiveIntegerField(default=0)

    upload_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    staged_file = models.FileField(
        storage=staging_storage, max_length=100, blank=True, editable=False
    )
    original_filename = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    md5 = models.CharField(max_length=32, blank=True)
    drive_file_id = models.CharField(max_length=100, blank=True)
    upload_attempts = models.PositiveIntegerField(default=0)
    upload_started_at = models.DateTimeField(null=True, blank=True)
    uploaded_at = models.DateTimeField(null=True, blank=True)
    upload_error = models.TextField(blank=True)

    class Meta:
        # id breaks ties so ordering within an item is always deterministic.
        ordering = ["order", "id"]
        indexes = [models.Index(fields=["item", "order"])]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="uploaded") | ~Q(drive_file_id=""),
                name="uploaded_photo_has_drive_file_id",
            )
        ]

    def __str__(self):
        return self.title or f"Photo {self.order} of {self.item}"

    @property
    def drive_url(self):
        if self.status == self.Status.UPLOADED and self.drive_file_id:
            return f"https://drive.google.com/file/d/{self.drive_file_id}/view"
        return ""


def new_join_token():
    return secrets.token_urlsafe(32)


class CaptureSession(models.Model):
    """A phone camera connection. At most one session is active at a time."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for phone"
        JOIN_REQUESTED = "join_requested", "Phone asking to join"
        CONNECTED = "connected", "Connected"
        DENIED = "denied", "Denied"
        DISCONNECTED = "disconnected", "Disconnected"
        ENDED = "ended", "Ended"

    ACTIVE_STATUSES = (Status.WAITING, Status.JOIN_REQUESTED, Status.CONNECTED)
    FINAL_STATUSES = (Status.DENIED, Status.DISCONNECTED, Status.ENDED)

    join_token = models.CharField(
        max_length=64, unique=True, default=new_join_token, editable=False
    )
    phone_token = models.CharField(
        max_length=64, blank=True, db_index=True, editable=False
    )
    status = models.CharField(
        max_length=14, choices=Status.choices, default=Status.WAITING, db_index=True
    )
    phone_user_agent = models.CharField(max_length=300, blank=True)
    phone_last_seen = models.DateTimeField(null=True, blank=True)
    camera_error = models.TextField(blank=True)
    camera_info = models.JSONField(default=dict, blank=True)
    # The laptop's wish for the phone camera. Each request bumps the counter,
    # so pressing Lock again makes the phone measure the light afresh.
    camera_lock = models.BooleanField(default=False)
    camera_lock_request = models.PositiveIntegerField(default=0)
    # What the phone last reported doing about a lock request.
    camera_lock_status = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            # A constant expression makes every active row collide with the others.
            models.UniqueConstraint(
                Value(1),
                condition=Q(status__in=["waiting", "join_requested", "connected"]),
                name="one_active_capture_session",
            )
        ]

    def __str__(self):
        return f"Capture session {self.pk} ({self.status})"

    @property
    def is_active(self):
        return self.status in self.ACTIVE_STATUSES


def capture_file_name(capture_id, extension):
    return f"captures/{capture_id}{extension}"


class Capture(models.Model):
    """A photo taken by the phone that the operator has not yet reviewed.

    A capture without an item is a test photo from the Connect phone page. It
    is only for checking the camera and can never be uploaded.
    """

    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        TAKING = "taking", "Taking"
        RECEIVED = "received", "Received"
        FAILED = "failed", "Failed"
        ACCEPTED = "accepted", "Accepted"
        DISCARDED = "discarded", "Discarded"

    class Method(models.TextChoices):
        IMAGE_CAPTURE = "image_capture", "Full resolution"
        IMAGE_CAPTURE_DEFAULT = "image_capture_default", "Default resolution"
        VIDEO_FRAME = "video_frame", "Video frame"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        CaptureSession, on_delete=models.PROTECT, related_name="captures"
    )
    item = models.ForeignKey(
        Item,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="captures",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.REQUESTED,
        db_index=True,
    )
    file = models.FileField(
        storage=staging_storage, max_length=100, blank=True, editable=False
    )
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    method = models.CharField(max_length=21, choices=Method.choices, blank=True)
    # Quarter turns clockwise applied to the file since the phone sent it.
    rotation = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    photo = models.OneToOneField(
        Photo,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="capture",
    )
    requested_at = models.DateTimeField(default=timezone.now)
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-requested_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["session"],
                condition=Q(status__in=["requested", "taking"]),
                name="one_outstanding_capture_per_session",
            ),
            models.UniqueConstraint(
                fields=["item"],
                condition=Q(status="received"),
                name="one_received_capture_per_item",
            ),
        ]

    def __str__(self):
        return f"Capture {self.id} ({self.status})"
