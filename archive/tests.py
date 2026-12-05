import datetime
import hashlib
import json
import re
import sqlite3
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django import forms
from django.contrib import messages
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.handlers.wsgi import WSGIHandler
from django.core.management import CommandError, call_command
from django.db import transaction
from django.db.models import ProtectedError
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.test import (
    Client,
    RequestFactory,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse
from django.utils import timezone

from . import context_processors, drive
from .dates import (
    date_bounds,
    date_range_bounds,
    format_date_range,
    format_partial_date,
    validate_partial_date,
)
from .forms import ItemForm
from . import photos
from .management.commands import backup_database
from .models import (
    NO_PERSON_MESSAGE,
    Capture,
    CaptureSession,
    DocumentType,
    Item,
    Language,
    Location,
    Person,
    Photo,
)


class DateBoundsTests(SimpleTestCase):
    def test_unknown(self):
        self.assertEqual(date_bounds(None, None, None), (None, None))

    def test_year_only(self):
        self.assertEqual(
            date_bounds(1950, None, None),
            (datetime.date(1950, 1, 1), datetime.date(1950, 12, 31)),
        )

    def test_month_level(self):
        self.assertEqual(
            date_bounds(1950, 2, None),
            (datetime.date(1950, 2, 1), datetime.date(1950, 2, 28)),
        )
        self.assertEqual(date_bounds(1952, 2, None)[1], datetime.date(1952, 2, 29))

    def test_exact(self):
        exact = datetime.date(1950, 3, 4)
        self.assertEqual(date_bounds(1950, 3, 4), (exact, exact))

    def test_leap_day(self):
        self.assertEqual(date_bounds(2000, 2, 29)[0], datetime.date(2000, 2, 29))
        for year in (1900, 1950):
            with self.assertRaises(ValidationError):
                validate_partial_date(year, 2, 29)

    def test_invalid(self):
        for parts in [
            (None, 1, None),
            (None, None, 5),
            (1950, None, 5),
            (1950, 13, None),
            (1950, 0, None),
            (1950, 4, 31),
            (0, None, None),
            (10000, None, None),
        ]:
            with self.assertRaises(ValidationError, msg=parts):
                validate_partial_date(*parts)

    def test_format(self):
        self.assertEqual(format_partial_date(None, None, None), "")
        self.assertEqual(format_partial_date(1950, None, None), "1950")
        self.assertEqual(format_partial_date(1950, 3, None), "1950-03")
        self.assertEqual(format_partial_date(1950, 3, 4), "1950-03-04")


class DateRangeTests(SimpleTestCase):
    BLANK = (None, None, None)

    def test_bounds_span_start_to_end(self):
        cases = [
            ((1900, None, None), (1908, None, None), "1900-01-01", "1908-12-31"),
            ((1923, 1, None), (1923, 6, None), "1923-01-01", "1923-06-30"),
            ((1923, 1, 5), (1923, 2, None), "1923-01-05", "1923-02-28"),
            ((1950, None, None), self.BLANK, "1950-01-01", "1950-12-31"),
        ]
        for start, end, earliest, latest in cases:
            with self.subTest(start=start, end=end):
                self.assertEqual(
                    date_range_bounds(start, end),
                    (
                        datetime.date.fromisoformat(earliest),
                        datetime.date.fromisoformat(latest),
                    ),
                )
        self.assertEqual(date_range_bounds(self.BLANK, self.BLANK), (None, None))

    def test_invalid_ranges(self):
        for start, end in [
            (self.BLANK, (1908, None, None)),
            ((1908, None, None), (1900, None, None)),
            ((1908, None, None), (1908, None, None)),
            ((1923, None, None), (1923, 6, None)),
            ((1923, 6, None), (1923, 6, 30)),
            ((1923, 6, None), (1923, 13, None)),
            ((1923, 6, None), (None, 7, None)),
        ]:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValidationError):
                    date_range_bounds(start, end)

    def test_format(self):
        self.assertEqual(
            format_date_range((1900, None, None), (1908, None, None)), "1900 – 1908"
        )
        self.assertEqual(
            format_date_range((1923, 1, None), (1923, 6, None)), "1923-01 – 1923-06"
        )
        self.assertEqual(format_date_range((1923, 1, None), self.BLANK), "1923-01")
        self.assertEqual(format_date_range(self.BLANK, self.BLANK), "")


class ItemTestCase(TestCase):
    def setUp(self):
        self.anna = Person.objects.create(first_name="Anna", last_name="Smith")
        self.bob = Person.objects.create(first_name="Bob")

    def make_item(self, **kwargs):
        kwargs.setdefault("title", "Letter")
        kwargs.setdefault("person", self.anna)
        item = Item(**kwargs)
        item.save_with_people()
        return item


class ItemDateTests(ItemTestCase):
    def test_bounds_computed_on_save(self):
        item = self.make_item(
            date_year=1950, associated_date_year=1951, associated_date_month=2
        )
        item.refresh_from_db()
        self.assertEqual(item.date_earliest, datetime.date(1950, 1, 1))
        self.assertEqual(item.date_latest, datetime.date(1950, 12, 31))
        self.assertEqual(item.associated_date_latest, datetime.date(1951, 2, 28))

    def test_unknown_dates_are_null(self):
        item = self.make_item()
        self.assertIsNone(item.date_earliest)
        self.assertIsNone(item.associated_date_latest)

    def test_update_recomputes(self):
        item = self.make_item(date_year=1950)
        item.date_month, item.date_day = 3, 4
        item.save()
        item.refresh_from_db()
        self.assertEqual(item.date_earliest, datetime.date(1950, 3, 4))
        self.assertEqual(item.date_latest, datetime.date(1950, 3, 4))

    def test_partial_update_fields_cannot_leave_stale_bounds(self):
        item = self.make_item(date_year=1950)
        item.date_year = 1960
        item.save(update_fields=["date_year"])
        item.refresh_from_db()
        self.assertEqual(item.date_earliest, datetime.date(1960, 1, 1))

    def test_clearing_date_clears_bounds(self):
        item = self.make_item(date_year=1950)
        item.date_year = None
        item.save()
        item.refresh_from_db()
        self.assertIsNone(item.date_earliest)

    def test_invalid_date_rejected(self):
        item = Item(title="x", person=self.anna, date_year=1950, date_day=3)
        with self.assertRaises(ValidationError):
            item.save_with_people()
        with self.assertRaises(ValidationError):
            item.save()
        self.assertFalse(Item.objects.exists())

    def test_range_bounds_and_display(self):
        item = self.make_item(
            date_year=1900,
            date_end_year=1908,
            associated_date_year=1923,
            associated_date_month=1,
            associated_date_end_year=1923,
            associated_date_end_month=6,
        )
        item.refresh_from_db()
        self.assertEqual(
            (item.date_earliest, item.date_latest),
            (datetime.date(1900, 1, 1), datetime.date(1908, 12, 31)),
        )
        self.assertEqual(item.associated_date_latest, datetime.date(1923, 6, 30))
        self.assertEqual(item.display_date, "1900 – 1908")
        self.assertEqual(item.display_associated_date, "1923-01 – 1923-06")
        item.date_end_year = None
        item.save(update_fields=["date_end_year"])
        item.refresh_from_db()
        self.assertEqual(item.date_latest, datetime.date(1900, 12, 31))

    def test_invalid_range_reported_on_end_year(self):
        item = Item(title="x", person=self.anna, date_year=1908, date_end_year=1900)
        with self.assertRaises(ValidationError) as caught:
            item.full_clean()
        self.assertEqual(list(caught.exception.message_dict), ["date_end_year"])
        with self.assertRaises(ValidationError):
            item.save_with_people()
        self.assertFalse(Item.objects.exists())

    def test_bulk_paths(self):
        item = self.make_item(date_year=1950)
        with self.assertRaises(ValueError):
            Item.objects.update(date_end_year=1960)
        with self.assertRaises(ValueError):
            Item.objects.update(date_year=1960)
        with self.assertRaises(ValueError):
            Item.objects.bulk_update([item], ["date_earliest"])
        Item.objects.update(title="Renamed")
        created = Item.objects.bulk_create(
            [
                Item(
                    title="B",
                    person=self.anna,
                    date_year=2000,
                    date_month=2,
                    date_day=29,
                )
            ]
        )[0]
        self.assertEqual(created.date_latest, datetime.date(2000, 2, 29))


class ItemPeopleTests(ItemTestCase):
    def test_no_people_rejected(self):
        with self.assertRaises(ValidationError):
            Item(title="x").save_with_people()
        self.assertFalse(Item.objects.exists())

    def test_primary_only_associated_only_or_both(self):
        self.make_item(title="a")
        b = Item(title="b")
        b.save_with_people([self.bob])
        c = Item(title="c", person=self.anna)
        c.save_with_people([self.bob])
        self.assertEqual(list(b.associated_people.all()), [self.bob])
        self.assertEqual(Item.objects.count(), 3)

    def test_failed_save_rolls_back(self):
        item = Item(title="x", person=self.anna, date_day=1)
        with self.assertRaises(ValidationError):
            item.save_with_people([self.bob])
        self.assertFalse(Item.objects.exists())

    def test_cannot_remove_last_person(self):
        item = Item(title="x")
        item.save_with_people([self.bob])
        # Each attempt gets its own savepoint: m2m remove/clear use a
        # savepoint-less atomic block that breaks the surrounding test transaction.
        attempts = [
            lambda: item.associated_people.remove(self.bob),
            lambda: item.associated_people.clear(),
            lambda: self.bob.associated_items.remove(item),
            lambda: self.bob.associated_items.clear(),
            lambda: item.save_with_people([]),
        ]
        for attempt in attempts:
            with self.assertRaises(ValidationError), transaction.atomic():
                attempt()
        self.assertEqual(item.associated_people.count(), 1)

    def test_cannot_clear_primary_without_associated(self):
        item = self.make_item()
        item.person = None
        with self.assertRaises(ValidationError):
            item.save()
        with self.assertRaises(ValueError):
            Item.objects.update(person=None)

    def test_can_clear_primary_with_associated(self):
        item = Item(title="x", person=self.anna)
        item.save_with_people([self.bob])
        item.person = None
        item.save()
        item.refresh_from_db()
        self.assertIsNone(item.person)

    def test_removal_allowed_when_primary_person_exists(self):
        item = Item(title="x", person=self.anna)
        item.save_with_people([self.bob])
        item.associated_people.remove(self.bob)
        self.assertEqual(item.associated_people.count(), 0)

    def test_replace_people(self):
        carol = Person.objects.create(first_name="Carol")
        item = Item(title="x")
        item.save_with_people([self.bob])
        item.replace_associated_people([carol])
        self.assertEqual(list(item.associated_people.all()), [carol])
        with self.assertRaises(ValidationError):
            item.replace_associated_people([])

    def test_edit_swaps_people_via_save_with_people(self):
        carol = Person.objects.create(first_name="Carol")
        item = Item(title="x")
        item.save_with_people([self.bob])
        item.title = "y"
        item.save_with_people([carol])
        self.assertEqual(list(item.associated_people.all()), [carol])

    def test_person_deletion_is_protected(self):
        item = Item(title="x")
        item.save_with_people([self.bob])
        with self.assertRaises(ProtectedError):
            self.bob.delete()
        self.make_item(title="y")
        with self.assertRaises(ProtectedError):
            self.anna.delete()

    def test_lookup_deletion_is_protected(self):
        kind = DocumentType.objects.create(name="Letter")
        self.make_item(document_type=kind)
        with self.assertRaises(ProtectedError):
            kind.delete()

    def test_languages(self):
        item = self.make_item()
        item.languages.add(Language.objects.create(name="German"))
        self.assertEqual(item.languages.count(), 1)


class PhotoOrderingTests(ItemTestCase):
    def test_ordered_by_order_then_id(self):
        item = self.make_item()
        other = self.make_item(title="other")
        second = Photo.objects.create(item=item, order=2, title="back")
        first_a = Photo.objects.create(item=item, order=1, title="front")
        first_b = Photo.objects.create(item=item, order=1, title="front 2")
        Photo.objects.create(item=other, order=0)
        self.assertEqual(list(item.photos.all()), [first_a, first_b, second])

    def test_item_with_photos_cannot_be_deleted(self):
        item = self.make_item()
        Photo.objects.create(item=item)
        with self.assertRaises(ProtectedError):
            item.delete()


class BaseTemplateTests(TestCase):
    def test_home_renders_base_page(self):
        response = self.client.get(reverse("archive:home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "base_page.html")
        self.assertTemplateUsed(response, "includes/navbar.html")
        self.assertTemplateUsed(response, "includes/messages.html")
        self.assertContains(response, 'name="csrf-token"')
        self.assertContains(response, 'id="django-messages"')
        self.assertIn("csrftoken", response.cookies)

    def test_navbar_links_to_new_item(self):
        response = self.client.get(reverse("archive:person_list"))
        self.assertContains(
            response, f'href="{reverse("archive:item_create")}"', count=1
        )

    def test_shared_assets_are_linked_and_present(self):
        response = self.client.get(reverse("archive:home"))
        for path in [
            "archive/vendor/bootstrap-5.3.9/css/bootstrap.min.css",
            "archive/vendor/bootstrap-icons-1.13.2/bootstrap-icons.min.css",
            "archive/vendor/tom-select-2.7.0/css/tom-select.bootstrap5.min.css",
            "archive/vendor/cash-8.1.5/cash.min.js",
            "archive/vendor/bootstrap-5.3.9/js/bootstrap.bundle.min.js",
            "archive/vendor/tom-select-2.7.0/js/tom-select.complete.min.js",
            "archive/js/base.js",
        ]:
            with self.subTest(path=path):
                self.assertContains(response, static(path))
                self.assertIsNotNone(finders.find(path))
        self.assertIsNotNone(
            finders.find(
                "archive/vendor/bootstrap-icons-1.13.2/fonts/bootstrap-icons.woff2"
            )
        )

    def test_django_messages_are_exposed_as_json(self):
        request = RequestFactory().get("/")
        SessionMiddleware(lambda r: None).process_request(request)
        MessageMiddleware(lambda r: None).process_request(request)
        messages.error(request, "Something <went> wrong")
        html = render_to_string("archive/home.html", request=request)
        payload = re.search(
            r'<script id="django-messages" type="application/json">(.*?)</script>',
            html,
        )
        self.assertEqual(
            json.loads(payload.group(1)),
            [{"message": "Something <went> wrong", "level": "error"}],
        )
        self.assertTrue(messages.get_messages(request).used)


class FormFieldTemplateTests(SimpleTestCase):
    class SampleForm(forms.Form):
        name = forms.CharField(help_text="Full name")
        kind = forms.ChoiceField(choices=[("a", "A"), ("b", "B")])
        agree = forms.BooleanField()
        secret = forms.CharField(widget=forms.HiddenInput)

    def test_fields_use_bootstrap_classes(self):
        html = str(self.SampleForm())
        self.assertInHTML('<label class="form-label" for="id_name">Name</label>', html)
        self.assertIn('class="form-control"', html)
        self.assertIn('class="form-select"', html)
        self.assertIn('class="form-check-input"', html)
        self.assertIn('<div class="form-text" id="id_name_helptext">', html)
        self.assertInHTML('<input type="hidden" name="secret" id="id_secret">', html)

    def test_errors_are_shown_with_invalid_styling(self):
        form = self.SampleForm(data={})
        html = form["name"].as_field_group()
        self.assertIn("form-control is-invalid", html)
        self.assertIn('aria-invalid="true"', html)
        self.assertIn('<div class="invalid-feedback d-block">', html)


class PersonQuerySetTests(TestCase):
    def setUp(self):
        self.anna = Person.objects.create(first_name="Anna", last_name="Smith")
        self.anna.aliases.create(name="Nana")
        self.anna.aliases.create(name="Nan Smith")
        self.bob = Person.objects.create(first_name="Bob", last_name="Jones")
        self.mary = Person.objects.create(first_name="Mary")

    def test_search_matches_names_and_aliases(self):
        self.assertEqual(list(Person.objects.search("smi")), [self.anna])
        self.assertEqual(list(Person.objects.search("nana")), [self.anna])
        self.assertEqual(list(Person.objects.search("bob jones")), [self.bob])
        self.assertEqual(list(Person.objects.search("bob smith")), [])

    def test_search_without_query_returns_everyone_once(self):
        self.assertEqual(Person.objects.search(" ").count(), 3)
        self.assertEqual(list(Person.objects.search("n")).count(self.anna), 1)

    def test_possible_matches(self):
        matches = Person.objects.possible_matches
        self.assertEqual(list(matches("anna", "SMITH")), [self.anna])
        self.assertEqual(list(matches("Anna", "")), [self.anna])
        self.assertEqual(list(matches("Anna", "Brown")), [])
        self.assertEqual(list(matches("Mary", "Brown")), [self.mary])
        self.assertEqual(list(matches("Nana", "")), [self.anna])
        self.assertEqual(list(matches("Nan", "Smith")), [self.anna])
        self.assertEqual(list(matches("Nana", "Brown")), [])


class ItemFormTests(ItemTestCase):
    def data(self, **overrides):
        data = {"title": "Letter", "person": str(self.anna.pk)}
        data.update(overrides)
        return data

    def test_requires_a_person(self):
        form = ItemForm(data=self.data(person=""))
        self.assertFalse(form.is_valid())
        self.assertIn(NO_PERSON_MESSAGE, form.non_field_errors())

    def test_associated_people_alone_are_enough(self):
        form = ItemForm(data=self.data(person="", associated_people=[self.bob.pk]))
        self.assertTrue(form.is_valid(), form.errors)
        item = form.save()
        self.assertIsNone(item.person)
        self.assertEqual(list(item.associated_people.all()), [self.bob])

    def test_saves_relationships_and_dates(self):
        english = Language.objects.create(name="English")
        sent_from = Location.objects.create(name="Cardiff")
        sent_to = Location.objects.create(name="Riga")
        letter = DocumentType.objects.create(name="Letter")
        form = ItemForm(
            data=self.data(
                associated_people=[self.bob.pk],
                languages=[english.pk],
                locations=[sent_from.pk, sent_to.pk],
                document_type=letter.pk,
                date_year="1952",
                date_month="2",
                date_day="29",
            )
        )
        self.assertTrue(form.is_valid(), form.errors)
        item = form.save()
        item.refresh_from_db()
        self.assertEqual(item.person, self.anna)
        self.assertEqual(list(item.associated_people.all()), [self.bob])
        self.assertEqual(list(item.languages.all()), [english])
        self.assertEqual(list(item.locations.all()), [sent_from, sent_to])
        self.assertEqual(item.document_type, letter)
        self.assertEqual(item.date_earliest, datetime.date(1952, 2, 29))

    def test_invalid_date_is_reported_on_year(self):
        form = ItemForm(data=self.data(date_year="1950", date_month="2", date_day="29"))
        self.assertFalse(form.is_valid())
        self.assertIn("date_year", form.errors)
        form = ItemForm(data=self.data(associated_date_day="3"))
        self.assertFalse(form.is_valid())
        self.assertIn("associated_date_year", form.errors)

    def test_edit_cannot_remove_last_person(self):
        item = self.make_item()
        form = ItemForm(data=self.data(person=""), instance=item)
        self.assertFalse(form.is_valid())
        item.refresh_from_db()
        self.assertEqual(item.person, self.anna)

    def test_edit_replaces_people(self):
        item = Item(title="Letter")
        item.save_with_people([self.anna])
        form = ItemForm(
            data=self.data(person="", associated_people=[self.bob.pk]), instance=item
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertEqual(list(item.associated_people.all()), [self.bob])

    def test_picker_renders_only_selected_options(self):
        html = str(ItemForm(data=self.data(associated_people=[self.bob.pk]))["person"])
        self.assertIn("data-picker", html)
        self.assertIn(f'data-search-url="{reverse("archive:person_search")}"', html)
        self.assertIn('data-create-kind="person"', html)
        self.assertInHTML(
            f'<option value="{self.anna.pk}" selected>Anna Smith</option>', html
        )
        self.assertNotIn("Bob", html)

    def test_picker_keeps_submitted_selection_on_error(self):
        form = ItemForm(
            data=self.data(title="", associated_people=[self.bob.pk, self.anna.pk])
        )
        self.assertFalse(form.is_valid())
        html = str(form["associated_people"])
        self.assertInHTML(f'<option value="{self.bob.pk}" selected>Bob</option>', html)
        self.assertInHTML(
            f'<option value="{self.anna.pk}" selected>Anna Smith</option>', html
        )


class ItemViewTests(ItemTestCase):
    def test_create_page(self):
        response = self.client.get(reverse("archive:item_create"))
        self.assertContains(response, "New item")
        self.assertContains(response, 'id="person-create-modal"')
        self.assertContains(response, "archive/js/picker.js")
        self.assertContains(response, "Save the item before adding photos.")

    def test_invalid_create_shows_errors_and_keeps_input(self):
        response = self.client.post(
            reverse("archive:item_create"),
            {
                "title": "Unsaved title",
                "associated_people": [self.bob.pk],
                "date_day": "3",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Item.objects.count(), 0)
        self.assertContains(response, 'value="Unsaved title"')
        self.assertContains(
            response, f'<option value="{self.bob.pk}" selected>Bob</option>', html=True
        )
        response = self.client.post(
            reverse("archive:item_create"), {"title": "No people"}
        )
        self.assertContains(response, NO_PERSON_MESSAGE)
        self.assertEqual(Item.objects.count(), 0)

    def test_create_redirects_to_view_mode(self):
        response = self.client.post(
            reverse("archive:item_create"),
            {"title": "Census", "person": self.anna.pk, "date_year": "1911"},
            follow=True,
        )
        item = Item.objects.get()
        self.assertRedirects(response, reverse("archive:item_detail", args=[item.pk]))
        self.assertContains(response, "Item created.")
        self.assertContains(response, "1911")
        self.assertNotContains(response, "novalidate")
        self.assertContains(response, reverse("archive:item_edit", args=[item.pk]))

    def test_detail_shows_metadata_read_only(self):
        item = self.make_item(
            title="Passport",
            date_year=1950,
            date_month=3,
            document_type=DocumentType.objects.create(name="Passport"),
        )
        item.associated_people.add(self.bob)
        item.locations.add(
            Location.objects.create(name="Riga"), Location.objects.create(name="Paris")
        )
        item.languages.add(Language.objects.create(name="Latvian"))
        response = self.client.get(item.get_absolute_url())
        for text in [
            "Passport",
            "1950-03",
            "Paris, Riga",
            "Latvian",
            "Anna Smith",
            "Bob",
        ]:
            self.assertContains(response, text)
        self.assertContains(response, "Add photos")
        self.assertNotContains(response, "<select")

    def test_missing_item_is_404(self):
        response = self.client.get(reverse("archive:item_detail", args=[999]))
        self.assertEqual(response.status_code, 404)

    def test_edit(self):
        item = self.make_item()
        url = reverse("archive:item_edit", args=[item.pk])
        response = self.client.get(url)
        self.assertContains(response, 'value="Letter"')
        self.assertContains(
            response,
            f'<option value="{self.anna.pk}" selected>Anna Smith</option>',
            html=True,
        )
        response = self.client.post(url, {"title": "Renamed", "person": self.bob.pk})
        self.assertRedirects(response, item.get_absolute_url())
        item.refresh_from_db()
        self.assertEqual((item.title, item.person), ("Renamed", self.bob))

    def test_invalid_edit_does_not_save(self):
        item = self.make_item()
        url = reverse("archive:item_edit", args=[item.pk])
        response = self.client.post(url, {"title": "Renamed", "person": ""})
        self.assertContains(response, NO_PERSON_MESSAGE)
        item.refresh_from_db()
        self.assertEqual((item.title, item.person), ("Letter", self.anna))


class PickerEndpointTests(TestCase):
    def setUp(self):
        self.anna = Person.objects.create(first_name="Anna", last_name="Smith")
        self.anna.aliases.create(name="Nana")

    def test_person_search_matches_alias(self):
        response = self.client.get(reverse("archive:person_search"), {"q": "nan"})
        self.assertEqual(
            response.json(),
            {
                "results": [
                    {"id": self.anna.pk, "text": "Anna Smith", "aliases": "Nana"}
                ]
            },
        )

    def test_person_create_validates(self):
        response = self.client.post(reverse("archive:person_create"), {})
        self.assertEqual(response.status_code, 400)
        self.assertIn("first_name", response.json()["errors"])

    def test_person_create_warns_about_matches_then_allows_confirm(self):
        url = reverse("archive:person_create")
        response = self.client.post(url, {"first_name": "Nana"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["matches"][0]["id"], self.anna.pk)
        self.assertEqual(Person.objects.count(), 1)
        response = self.client.post(url, {"first_name": "Nana", "confirm": "true"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["text"], "Nana")
        self.assertEqual(Person.objects.count(), 2)

    def test_person_create_without_matches(self):
        response = self.client.post(
            reverse("archive:person_create"),
            {"first_name": " Bob ", "last_name": "Jones"},
        )
        self.assertEqual(response.status_code, 201)
        person = Person.objects.get(pk=response.json()["id"])
        self.assertEqual((person.first_name, person.last_name), ("Bob", "Jones"))

    def test_create_endpoints_require_post(self):
        for name in [
            "person_create",
            "language_create",
            "location_create",
            "document_type_create",
        ]:
            with self.subTest(name=name):
                response = self.client.get(reverse(f"archive:{name}"))
                self.assertEqual(response.status_code, 405)

    def test_create_endpoints_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("archive:language_create"), {"name": "Welsh"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Language.objects.exists())

    def test_named_records(self):
        for model, prefix in [
            (Language, "language"),
            (Location, "location"),
            (DocumentType, "document_type"),
        ]:
            with self.subTest(model=model.__name__):
                create = reverse(f"archive:{prefix}_create")
                response = self.client.post(create, {"name": " Letter "})
                self.assertEqual(response.status_code, 201)
                record = model.objects.get()
                self.assertEqual(response.json(), {"id": record.pk, "text": "Letter"})
                response = self.client.post(create, {"name": "LETTER"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["id"], record.pk)
                self.assertEqual(model.objects.count(), 1)
                response = self.client.post(create, {"name": "  "})
                self.assertEqual(response.status_code, 400)
                self.assertIn("name", response.json()["errors"])
                search = reverse(f"archive:{prefix}_search")
                self.assertEqual(
                    self.client.get(search, {"q": "lett"}).json()["results"],
                    [{"id": record.pk, "text": "Letter"}],
                )
                self.assertEqual(
                    self.client.get(search, {"q": "xyz"}).json()["results"], []
                )

    def test_named_record_length_follows_model(self):
        long_name = "x" * 150
        response = self.client.post(
            reverse("archive:location_create"), {"name": long_name}
        )
        self.assertEqual(response.status_code, 201)
        response = self.client.post(
            reverse("archive:language_create"), {"name": long_name}
        )
        self.assertEqual(response.status_code, 400)


class ItemSearchTests(ItemTestCase):
    def search(self, **params):
        response = self.client.get(reverse("archive:home"), params)
        self.assertEqual(response.status_code, 200)
        return [item.title for item in response.context["page"].object_list]

    def test_home_lists_items_and_new_button(self):
        self.make_item(title="Birth certificate")
        response = self.client.get(reverse("archive:home"))
        self.assertContains(response, "Birth certificate")
        self.assertContains(response, reverse("archive:item_create"))

    def test_text_search_covers_metadata_people_and_aliases(self):
        welsh = Language.objects.create(name="Welsh")
        deed = DocumentType.objects.create(name="Deed")
        self.anna.aliases.create(name="Annie")
        a = self.make_item(title="Letter", transcription="Dear Mam")
        a.languages.add(welsh)
        a.locations.add(Location.objects.create(name="Cardiff"))
        Item(title="Land", document_type=deed).save_with_people([self.bob])
        for query, expected in [
            ("mam", ["Letter"]),
            ("cardiff", ["Letter"]),
            ("annie", ["Letter"]),
            ("smith letter", ["Letter"]),
            ("welsh", ["Letter"]),
            ("deed", ["Land"]),
            ("bob", ["Land"]),
            ("smith bob", []),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.search(q=query), expected)

    def test_filters_do_not_duplicate_items(self):
        item = self.make_item(title="Letter")
        item.replace_associated_people([self.anna, self.bob])
        self.assertEqual(self.search(q="a"), ["Letter"])

    def test_date_range_overlap(self):
        self.make_item(title="Unknown")
        self.make_item(title="Year", date_year=1950)
        self.make_item(title="Month", date_year=1950, date_month=2)
        self.make_item(title="Leap", date_year=2000, date_month=2, date_day=29)
        self.assertEqual(
            self.search(date_from="1950-02", date_to="1950-02"), ["Month", "Year"]
        )
        self.assertEqual(self.search(date_from="1950-03-01", date_to="1999"), ["Year"])
        self.assertEqual(self.search(date_from="2000-02-29"), ["Leap"])
        self.assertEqual(self.search(date_to="1950-01-31"), ["Year"])
        self.assertEqual(self.search(date_from="2000-03"), [])

    def test_date_range_matches_associated_date(self):
        self.make_item(title="Copy", date_year=2000, associated_date_year=1900)
        self.assertEqual(self.search(date_from="1899", date_to="1900"), ["Copy"])
        self.assertEqual(self.search(date_from="2000", date_to="2000"), ["Copy"])
        self.assertEqual(self.search(date_from="1950", date_to="1960"), [])

    def test_invalid_dates_show_errors(self):
        self.make_item()
        for params in [
            {"date_from": "1950-02-30"},
            {"date_from": "soon"},
            {"date_from": "1960", "date_to": "1950"},
        ]:
            with self.subTest(params=params):
                response = self.client.get(reverse("archive:home"), params)
                self.assertTrue(response.context["form"].errors)
                self.assertEqual(list(response.context["page"].object_list), [])

    def test_select_filters(self):
        welsh = Language.objects.create(name="Welsh")
        deed = DocumentType.objects.create(name="Deed")
        self.make_item(title="Plain")
        self.make_item(title="Deed", document_type=deed).languages.add(welsh)
        self.assertEqual(self.search(document_type=deed.pk), ["Deed"])
        self.assertEqual(self.search(language=welsh.pk), ["Deed"])

    def test_pagination(self):
        for n in range(27):
            self.make_item(title=f"Item {n:02d}")
        response = self.client.get(reverse("archive:home"), {"q": "item", "page": 2})
        self.assertEqual(len(response.context["page"].object_list), 2)
        response = self.client.get(reverse("archive:home"), {"q": "item"})
        self.assertContains(response, "q=item&amp;page=2")


class PersonPageTests(ItemTestCase):
    def test_list_and_search(self):
        self.anna.aliases.create(name="Annie")
        self.make_item(title="Letter")
        response = self.client.get(reverse("archive:person_list"))
        self.assertContains(response, "Anna Smith")
        self.assertContains(response, "Bob")
        response = self.client.get(reverse("archive:person_list"), {"q": "annie"})
        people = list(response.context["page"].object_list)
        self.assertEqual(people, [self.anna])
        self.assertEqual(people[0].primary_count, 1)

    def test_edit_names(self):
        url = reverse("archive:person_detail", args=[self.bob.pk])
        response = self.client.post(url, {"first_name": "Robert", "last_name": "Jones"})
        self.assertRedirects(response, url)
        self.bob.refresh_from_db()
        self.assertEqual(str(self.bob), "Robert Jones")
        response = self.client.post(url, {"first_name": "", "last_name": "X"})
        self.assertEqual(response.status_code, 400)
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.first_name, "Robert")

    def test_alias_add_edit_remove(self):
        page = reverse("archive:person_detail", args=[self.bob.pk])
        response = self.client.post(
            reverse("archive:alias_add", args=[self.bob.pk]), {"name": "Bobby"}
        )
        self.assertRedirects(response, page)
        alias = self.bob.aliases.get()
        self.assertContains(self.client.get(page), "Bobby")
        self.client.post(
            reverse("archive:alias_update", args=[alias.pk]), {"name": "Rob"}
        )
        alias.refresh_from_db()
        self.assertEqual(alias.name, "Rob")
        response = self.client.post(
            reverse("archive:alias_update", args=[alias.pk]), {"name": " "}, follow=True
        )
        alias.refresh_from_db()
        self.assertEqual(alias.name, "Rob")
        self.assertContains(response, "This field is required.")
        self.client.post(reverse("archive:alias_delete", args=[alias.pk]))
        self.assertFalse(self.bob.aliases.exists())

    def test_alias_changes_require_post(self):
        alias = self.bob.aliases.create(name="Bobby")
        for name in ["alias_update", "alias_delete"]:
            response = self.client.get(reverse(f"archive:{name}", args=[alias.pk]))
            self.assertEqual(response.status_code, 405)
        self.assertEqual(
            self.client.get(
                reverse("archive:alias_add", args=[self.bob.pk])
            ).status_code,
            405,
        )

    def test_lists_primary_and_associated_items(self):
        self.make_item(title="Mine", person=self.anna)
        other = self.make_item(title="Theirs", person=self.bob)
        other.replace_associated_people([self.anna])
        response = self.client.get(
            reverse("archive:person_detail", args=[self.anna.pk])
        )
        self.assertEqual([i.title for i in response.context["primary_items"]], ["Mine"])
        self.assertEqual(
            [i.title for i in response.context["associated_items"]], ["Theirs"]
        )


class PartialDateWorkflowTests(ItemTestCase):
    def post_item(self, **dates):
        data = {"title": "Dated", "person": self.anna.pk, **dates}
        return self.client.post(reverse("archive:item_create"), data)

    def test_partial_dates_round_trip_through_the_form(self):
        cases = [
            ({}, "", None, None),
            ({"date_year": 1950}, "1950", "1950-01-01", "1950-12-31"),
            (
                {"date_year": 1950, "date_month": 2},
                "1950-02",
                "1950-02-01",
                "1950-02-28",
            ),
            (
                {"date_year": 2000, "date_month": 2, "date_day": 29},
                "2000-02-29",
                "2000-02-29",
                "2000-02-29",
            ),
        ]
        for dates, display, earliest, latest in cases:
            with self.subTest(display=display):
                item = Item.objects.get(pk=self.post_item(**dates).url.split("/")[-2])
                self.assertEqual(item.display_date, display)
                self.assertEqual(
                    (item.date_earliest, item.date_latest),
                    tuple(
                        datetime.date.fromisoformat(d) if d else None
                        for d in (earliest, latest)
                    ),
                )

    def test_invalid_dates_are_rejected_and_nothing_is_saved(self):
        for dates in [
            {"date_year": 2023, "date_month": 2, "date_day": 29},
            {"date_year": 1900, "date_month": 2, "date_day": 29},
            {"date_year": 2000, "date_month": 13},
            {"date_month": 5},
            {"date_year": 1950, "date_day": 3},
            {
                "associated_date_year": 1950,
                "associated_date_month": 4,
                "associated_date_day": 31,
            },
        ]:
            with self.subTest(dates=dates):
                response = self.post_item(**dates)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
                self.assertFalse(Item.objects.exists())

    def test_editing_a_date_updates_bounds_and_search(self):
        item = self.make_item(title="Dated", date_year=1950)
        url = reverse("archive:item_edit", args=[item.pk])
        self.client.post(
            url,
            {
                "title": "Dated",
                "person": self.anna.pk,
                "date_year": 1960,
                "date_month": 6,
            },
        )
        item.refresh_from_db()
        self.assertEqual(item.date_earliest, datetime.date(1960, 6, 1))
        self.assertEqual(item.date_latest, datetime.date(1960, 6, 30))
        found = self.client.get(reverse("archive:home"), {"date_from": "1960-06-15"})
        self.assertEqual(list(found.context["page"].object_list), [item])
        missed = self.client.get(reverse("archive:home"), {"date_to": "1955"})
        self.assertEqual(list(missed.context["page"].object_list), [])

    def test_date_range_through_the_form_and_search(self):
        response = self.post_item(
            date_year=1923, date_month=1, date_end_year=1923, date_end_month=6
        )
        item = Item.objects.get(pk=response.url.split("/")[-2])
        self.assertEqual(item.display_date, "1923-01 – 1923-06")
        page = self.client.get(item.get_absolute_url())
        self.assertContains(page, "1923-01 – 1923-06")
        for query, found in [
            ({"date_from": "1923-05"}, [item]),
            ({"date_to": "1922"}, []),
            ({"date_from": "1923-07"}, []),
        ]:
            with self.subTest(query=query):
                result = self.client.get(reverse("archive:home"), query)
                self.assertEqual(list(result.context["page"].object_list), found)
        edit = self.client.get(reverse("archive:item_edit", args=[item.pk]))
        # Only the unused associated date keeps its end row hidden.
        self.assertContains(edit, 'd-none" data-date-end>', count=1)

    def test_invalid_range_shows_error_and_keeps_end_visible(self):
        response = self.post_item(date_year=1908, date_end_year=1900)
        self.assertEqual(response.status_code, 200)
        self.assertIn("date_end_year", response.context["form"].errors)
        self.assertContains(response, "The end date must be after the start date.")
        self.assertContains(response, 'class="row g-2 mt-0" data-date-end>')
        self.assertFalse(Item.objects.exists())

    def test_new_item_hides_end_date_until_requested(self):
        response = self.client.get(reverse("archive:item_create"))
        self.assertContains(response, 'd-none" data-date-end>', count=2)
        self.assertContains(response, "data-date-end-add><i", count=2)


def http_error(status):
    return drive.HttpError(mock.Mock(status=status), b"{}")


class DriveClientTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.object(drive, "build")
        self.build = patcher.start()
        self.addCleanup(patcher.stop)
        self.files = self.build.return_value.files.return_value
        self.client = drive.DriveClient("id", "secret", "token")

    def test_credentials_and_service(self):
        credentials = self.client.credentials
        self.assertEqual(credentials.refresh_token, "token")
        self.assertEqual(list(credentials.scopes), [drive.DRIVE_FILE_SCOPE])
        self.build.assert_called_once_with(
            "drive", "v3", credentials=credentials, cache_discovery=False
        )

    def test_generate_id(self):
        self.files.generateIds.return_value.execute.return_value = {"ids": ["abc"]}
        self.assertEqual(self.client.generate_id(), "abc")
        self.files.generateIds.assert_called_once_with(
            count=1, space="drive", type="files"
        )

    def test_get_file_returns_none_on_404(self):
        self.files.get.return_value.execute.side_effect = http_error(404)
        self.assertIsNone(self.client.get_file("x"))

    def test_get_file_reraises_other_errors(self):
        self.files.get.return_value.execute.side_effect = http_error(500)
        with self.assertRaises(drive.HttpError):
            self.client.get_file("x")

    def test_create_folder(self):
        self.files.create.return_value.execute.return_value = {"id": "f"}
        self.assertEqual(self.client.create_folder("f", "Name", "root"), {"id": "f"})
        body = self.files.create.call_args.kwargs["body"]
        self.assertEqual(body["mimeType"], drive.FOLDER_MIME_TYPE)
        self.assertEqual(body["parents"], ["root"])
        self.assertEqual(body["id"], "f")

    def test_create_folder_409_returns_existing(self):
        self.files.create.return_value.execute.side_effect = http_error(409)
        self.files.get.return_value.execute.return_value = {"id": "f"}
        self.assertEqual(self.client.create_folder("f", "Name", "root"), {"id": "f"})

    def test_create_folder_with_app_properties(self):
        self.files.create.return_value.execute.return_value = {"id": "f"}
        self.client.create_folder("f", "Name", "root", {"role": "x"})
        body = self.files.create.call_args.kwargs["body"]
        self.assertEqual(body["appProperties"], {"role": "x"})

    def test_trash_file(self):
        self.client.trash_file("f")
        self.files.update.assert_called_once_with(
            fileId="f", body={"trashed": True}, fields="id,trashed"
        )

    def test_trash_file_ignores_missing_file(self):
        self.files.update.return_value.execute.side_effect = http_error(404)
        self.client.trash_file("f")
        self.files.update.return_value.execute.side_effect = http_error(500)
        with self.assertRaises(drive.HttpError):
            self.client.trash_file("f")

    def test_find_files_builds_quoted_query(self):
        self.files.list.return_value.execute.return_value = {"files": [{"id": "a"}]}
        found = self.client.find_files("par'ent", {"role": "o'k\\"})
        self.assertEqual(found, [{"id": "a"}])
        kwargs = self.files.list.call_args.kwargs
        self.assertEqual(
            kwargs["q"],
            "'par\\'ent' in parents and trashed = false and "
            "appProperties has { key='role' and value='o\\'k\\\\' }",
        )
        self.assertEqual(
            kwargs["fields"], "nextPageToken,files(id,name,md5Checksum,size)"
        )

    def test_find_files_follows_pages(self):
        self.files.list.return_value.execute.side_effect = [
            {"files": [{"id": "a"}], "nextPageToken": "next"},
            {"files": [{"id": "b"}]},
        ]
        self.assertEqual(
            [f["id"] for f in self.client.find_files("p", {"k": "v"})], ["a", "b"]
        )

    def upload(self, path):
        return self.client.upload_file(
            "f", "a.jpg", "parent", path, "image/jpeg", {"photo": "1"}
        )

    def test_upload_file_runs_chunks_until_done(self):
        request = self.files.create.return_value
        request.next_chunk.side_effect = [(mock.Mock(), None), (None, {"id": "f"})]
        with tempfile.NamedTemporaryFile() as handle:
            self.assertEqual(self.upload(handle.name), {"id": "f"})
        self.assertEqual(request.next_chunk.call_count, 2)
        kwargs = self.files.create.call_args.kwargs
        self.assertEqual(kwargs["fields"], "id,md5Checksum,size")
        self.assertEqual(kwargs["body"]["appProperties"], {"photo": "1"})
        self.assertTrue(kwargs["media_body"].resumable())

    def test_upload_file_409_returns_existing(self):
        self.files.create.return_value.next_chunk.side_effect = http_error(409)
        self.files.get.return_value.execute.return_value = {"id": "f", "size": "1"}
        with tempfile.NamedTemporaryFile() as handle:
            self.assertEqual(self.upload(handle.name)["size"], "1")


class GetDriveClientTests(SimpleTestCase):
    def test_not_configured(self):
        with override_settings(
            GOOGLE_DRIVE={
                "client_id": "",
                "client_secret": "",
                "refresh_token": "",
                "folder_id": "",
            }
        ):
            with self.assertRaisesMessage(
                drive.DriveNotConfigured, "Google Drive is not configured"
            ):
                drive.get_drive_client()

    def test_configured(self):
        config = {
            "client_id": "i",
            "client_secret": "s",
            "refresh_token": "t",
            "folder_id": "f",
        }
        with override_settings(GOOGLE_DRIVE=config), mock.patch.object(drive, "build"):
            self.assertIsInstance(drive.get_drive_client(), drive.DriveClient)

    def test_never_calls_destructive_endpoints(self):
        source = Path(drive.__file__).read_text()
        code = "\n".join(
            line for line in source.splitlines() if not line.lstrip().startswith("#")
        )
        for forbidden in (".delete(", "permissions(", ".emptyTrash"):
            self.assertNotIn(forbidden, code)
        # Trashing is only allowed in trash_file, for photos the operator deletes.
        self.assertEqual(code.count('"trashed": True'), 1)
        self.assertEqual(code.count(".update("), 1)


CLIENT_ONLY = {
    "client_id": "i",
    "client_secret": "s",
    "refresh_token": "",
    "folder_id": "",
}


@override_settings(GOOGLE_DRIVE=CLIENT_ONLY)
class DriveAuthorizeCommandTests(SimpleTestCase):
    def setUp(self):
        flow_patch = mock.patch(
            "archive.management.commands.drive_authorize.InstalledAppFlow"
        )
        self.flow = flow_patch.start().from_client_config.return_value
        self.flow.credentials.refresh_token = "rtoken"
        self.addCleanup(flow_patch.stop)
        client_patch = mock.patch(
            "archive.management.commands.drive_authorize.DriveClient"
        )
        self.client = client_patch.start().return_value
        self.addCleanup(client_patch.stop)
        self.client.generate_id.return_value = "newid"
        self.client.create_folder.return_value = {
            "id": "newid",
            "name": "Heirloom archive",
            "mimeType": drive.FOLDER_MIME_TYPE,
        }

    def run_command(self, *args):
        out = StringIO()
        call_command("drive_authorize", *args, stdout=out)
        return out.getvalue()

    def test_creates_folder_and_prints_exports(self):
        output = self.run_command()
        self.client.create_folder.assert_called_once_with(
            "newid", "Heirloom archive", "root"
        )
        self.flow.run_local_server.assert_called_once_with(
            port=0, access_type="offline", prompt="consent", open_browser=True
        )
        self.assertIn("export GOOGLE_DRIVE_REFRESH_TOKEN=rtoken", output)
        self.assertIn("export GOOGLE_DRIVE_FOLDER_ID=newid", output)

    def test_folder_name_and_no_browser(self):
        self.run_command("--folder-name", "Heirloom dev", "--no-browser")
        self.assertEqual(self.client.create_folder.call_args.args[1], "Heirloom dev")
        self.assertFalse(self.flow.run_local_server.call_args.kwargs["open_browser"])

    def test_existing_folder_id_is_verified_not_created(self):
        self.client.get_file.return_value = {
            "id": "old",
            "mimeType": drive.FOLDER_MIME_TYPE,
        }
        output = self.run_command("--folder-id", "old")
        self.client.create_folder.assert_not_called()
        self.assertIn("export GOOGLE_DRIVE_FOLDER_ID=old", output)

    def test_unreachable_folder_fails(self):
        self.client.get_file.return_value = None
        with self.assertRaisesMessage(CommandError, "not reachable"):
            self.run_command("--folder-id", "old")

    def test_missing_refresh_token_fails(self):
        self.flow.credentials.refresh_token = None
        with self.assertRaisesMessage(CommandError, "refresh token"):
            self.run_command()

    @override_settings(
        GOOGLE_DRIVE={
            "client_id": "",
            "client_secret": "",
            "refresh_token": "",
            "folder_id": "",
        }
    )
    def test_requires_client_settings(self):
        with self.assertRaisesMessage(CommandError, "GOOGLE_OAUTH_CLIENT_ID"):
            self.run_command()


class FakeDriveClient:
    """In-memory stand-in for DriveClient."""

    def __init__(self):
        self.files = {}
        self.counter = 0
        self.uploads = []
        self.fail_upload = None
        self.lose_response = False
        self.corrupt = False

    def generate_id(self):
        self.counter += 1
        return f"id{self.counter}"

    def get_file(self, file_id):
        return self.files.get(file_id)

    def create_folder(self, file_id, name, parent_id, app_properties=None):
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mimeType": drive.FOLDER_MIME_TYPE,
            "parents": [parent_id],
            "trashed": False,
            "appProperties": app_properties or {},
        }
        return self.files[file_id]

    def find_files(self, parent_id, app_properties):
        return [
            f
            for f in self.files.values()
            if parent_id in f["parents"]
            and not f["trashed"]
            and app_properties.items() <= f.get("appProperties", {}).items()
        ]

    def upload_file(self, file_id, name, parent_id, path, mimetype, app_properties):
        if self.fail_upload:
            raise self.fail_upload
        data = Path(path).read_bytes()
        md5 = hashlib.md5(data).hexdigest()
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "parents": [parent_id],
            "md5Checksum": "0" * 32 if self.corrupt else md5,
            "size": str(len(data)),
            "trashed": False,
            "appProperties": app_properties,
        }
        self.uploads.append(file_id)
        if self.lose_response:
            raise OSError("connection lost")
        return self.files[file_id]

    def trash_file(self, file_id):
        if self.fail_upload:
            raise self.fail_upload
        if file_id in self.files:
            self.files[file_id]["trashed"] = True

    def open_media(self, file_id):
        return mock.Mock(
            iter_content=lambda chunk_size: iter([b"drive-", b"bytes"]),
            close=mock.Mock(),
        )


DRIVE_SETTINGS = {
    "client_id": "i",
    "client_secret": "s",
    "refresh_token": "t",
    "folder_id": "root",
}


class PhotoTestCase(ItemTestCase):
    def setUp(self):
        super().setUp()
        staging = tempfile.TemporaryDirectory()
        self.addCleanup(staging.cleanup)
        self.staging = Path(staging.name)
        for patcher in (
            override_settings(
                HEIRLOOM_STAGING_DIR=self.staging, GOOGLE_DRIVE=DRIVE_SETTINGS
            ),
        ):
            patcher.enable()
            self.addCleanup(patcher.disable)
        self.client = FakeDriveClient()
        self.item = self.make_item()

    def image(
        self, data=b"\xff\xd8jpeg-data", name="scan.JPG", content_type="image/jpeg"
    ):
        return SimpleUploadedFile(name, data, content_type=content_type)

    def stage(self, item=None, **kwargs):
        return photos.stage_photo(item or self.item, self.image(**kwargs))

    def staged_names(self):
        return sorted(p.name for p in self.staging.iterdir())


class StagePhotoTests(PhotoTestCase):
    def test_stages_file_with_checksum(self):
        data = b"hello image"
        photo = self.stage(data=data)
        self.assertEqual(photo.status, Photo.Status.PENDING)
        self.assertEqual(photo.md5, hashlib.md5(data).hexdigest())
        self.assertEqual(photo.size, len(data))
        self.assertEqual(photo.staged_file.name, f"{photo.upload_id}.jpg")
        self.assertEqual(Path(photo.staged_file.path).read_bytes(), data)
        self.assertEqual(self.staged_names(), [photo.staged_file.name])

    def test_order_increments_per_item(self):
        other = self.make_item(title="Other")
        orders = [self.stage().order, self.stage().order, self.stage(other).order]
        self.assertEqual(orders, [0, 1, 0])

    def test_rejects_non_image(self):
        with self.assertRaises(photos.PhotoStagingError):
            self.stage(name="a.pdf", content_type="application/pdf")
        self.assertEqual(Photo.objects.count(), 0)
        self.assertEqual(self.staged_names(), [])

    def test_rejects_empty_file(self):
        with self.assertRaises(photos.PhotoStagingError):
            self.stage(data=b"")
        self.assertEqual(self.staged_names(), [])

    def test_database_failure_removes_staged_file(self):
        with mock.patch.object(Photo, "save", side_effect=RuntimeError("db")):
            with self.assertRaises(RuntimeError):
                self.stage()
        self.assertEqual(self.staged_names(), [])


class UploadPhotoTests(PhotoTestCase):
    def upload(self, photo):
        return photos.upload_photo(photo, self.client)

    def test_success_deletes_staged_file_and_creates_folder_once(self):
        first, second = self.stage(), self.stage(data=b"second")
        first, second = self.upload(first), self.upload(second)
        for photo in (first, second):
            self.assertEqual(photo.status, Photo.Status.UPLOADED)
            self.assertFalse(photo.staged_file)
            self.assertIsNotNone(photo.uploaded_at)
            self.assertEqual(photo.upload_attempts, 1)
        self.assertEqual(self.staged_names(), [])
        self.item.refresh_from_db()
        folders = [
            f
            for f in self.client.files.values()
            if f.get("mimeType") == drive.FOLDER_MIME_TYPE
        ]
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0]["id"], self.item.drive_folder_id)
        self.assertEqual(folders[0]["parents"], ["root"])
        self.assertEqual(folders[0]["name"], f"{self.item.pk:05d} Letter")
        uploaded = self.client.files[first.drive_file_id]
        self.assertEqual(uploaded["parents"], [self.item.drive_folder_id])
        self.assertEqual(uploaded["name"], f"{self.item.pk:05d}-00 Letter.jpg")
        self.assertEqual(
            self.client.files[second.drive_file_id]["name"],
            f"{self.item.pk:05d}-01 Letter.jpg",
        )
        self.assertEqual(
            uploaded["appProperties"],
            {
                "heirloom_item_id": str(self.item.pk),
                "heirloom_upload_id": str(first.upload_id),
            },
        )
        self.assertEqual(
            first.drive_url,
            f"https://drive.google.com/file/d/{first.drive_file_id}/view",
        )

    def test_names_are_sanitised_and_truncated(self):
        item = self.make_item(title="A/B\x07" + "x" * 190)
        photo = self.upload(self.stage(item))
        name = self.client.files[photo.drive_file_id]["name"]
        self.assertLessEqual(len(name), 150)
        self.assertNotIn("/", name)
        self.assertNotIn("\x07", name)
        self.assertTrue(name.endswith(".jpg"))

    def test_api_failure_keeps_file_and_retry_succeeds(self):
        photo = self.stage()
        self.client.fail_upload = drive.HttpError(mock.Mock(status=500), b"{}")
        with self.assertLogs("archive.photos", level="ERROR"):
            photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertIn("HTTP 500", photo.upload_error)
        self.assertTrue(Path(photo.staged_file.path).exists())
        self.client.fail_upload = None
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.UPLOADED)
        self.assertEqual(photo.upload_error, "")
        self.assertEqual(photo.upload_attempts, 2)
        self.assertEqual(len(self.client.uploads), 1)

    def test_refresh_error_tells_user_to_reauthorize(self):
        photo = self.stage()
        self.client.fail_upload = drive.RefreshError("bad")
        with self.assertLogs("archive.photos", level="ERROR"):
            photo = self.upload(photo)
        self.assertIn("drive_authorize", photo.upload_error)

    def test_lost_response_retry_verifies_without_reuploading(self):
        photo = self.stage()
        self.client.lose_response = True
        with self.assertLogs("archive.photos", level="ERROR"):
            photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertIn("Could not reach", photo.upload_error)
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.UPLOADED)
        self.assertEqual(len(self.client.uploads), 1)

    def test_checksum_mismatch_fails_and_keeps_file(self):
        photo = self.stage()
        self.client.corrupt = True
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertIn("does not match", photo.upload_error)
        self.assertEqual(photo.drive_file_id, "")
        self.assertTrue(Path(photo.staged_file.path).exists())
        self.client.corrupt = False
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.UPLOADED)
        self.assertEqual(len(self.client.uploads), 2)

    def test_trashed_file_fails_with_restore_message(self):
        photo = self.upload(self.stage())
        Photo.objects.filter(pk=photo.pk).update(
            status=Photo.Status.FAILED, staged_file=""
        )
        self.client.files[photo.drive_file_id]["trashed"] = True
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertIn("trash", photo.upload_error)

    def test_missing_staged_file_fails(self):
        photo = self.stage()
        Path(photo.staged_file.path).unlink()
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertIn("missing", photo.upload_error)
        self.assertEqual(self.client.uploads, [])

    def test_second_call_while_uploading_does_nothing(self):
        photo = self.stage()
        Photo.objects.filter(pk=photo.pk).update(
            status=Photo.Status.UPLOADING, upload_started_at=timezone.now()
        )
        photo = self.upload(photo)
        self.assertEqual(photo.status, Photo.Status.UPLOADING)
        self.assertEqual(photo.upload_attempts, 0)
        self.assertEqual(self.client.files, {})

    def test_stale_uploading_is_recovered(self):
        photo = self.stage()
        old = timezone.now() - datetime.timedelta(
            minutes=photos.STALE_UPLOAD_MINUTES + 1
        )
        Photo.objects.filter(pk=photo.pk).update(
            status=Photo.Status.UPLOADING, upload_started_at=old
        )
        self.assertEqual(self.upload(photo).status, Photo.Status.UPLOADED)

    def test_uploaded_photo_is_not_uploaded_again(self):
        photo = self.upload(self.stage())
        self.assertEqual(self.upload(photo).upload_attempts, 1)
        self.assertEqual(len(self.client.uploads), 1)

    def test_not_configured_fails_cleanly(self):
        photo = self.stage()
        empty = dict.fromkeys(DRIVE_SETTINGS, "")
        with override_settings(GOOGLE_DRIVE=empty):
            with self.assertLogs("archive.photos", level="ERROR"):
                photo = photos.upload_photo(photo)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertIn("Google Drive is not configured", photo.upload_error)
        self.assertTrue(Path(photo.staged_file.path).exists())

    def test_uploaded_requires_drive_file_id(self):
        from django.db import IntegrityError

        photo = self.stage()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Photo.objects.filter(pk=photo.pk).update(status=Photo.Status.UPLOADED)


class PhotoViewTests(PhotoTestCase):
    def test_stage_view_stages_in_order_and_redirects(self):
        response = self.client_http.post(
            reverse("archive:photo_stage", args=[self.item.pk]),
            {
                "photos": [
                    self.image(b"one", "a.jpg"),
                    self.image(b"two", "b.png", "image/png"),
                    self.image(b"x", "c.pdf", "application/pdf"),
                ]
            },
        )
        self.assertRedirects(response, self.item.get_absolute_url())
        stored = list(self.item.photos.all())
        self.assertEqual([p.original_filename for p in stored], ["a.jpg", "b.png"])
        self.assertTrue(all(p.status == "pending" for p in stored))

    def test_stage_view_without_files(self):
        response = self.client_http.post(
            reverse("archive:photo_stage", args=[self.item.pk]), follow=True
        )
        self.assertContains(response, "Choose at least one photo")

    def test_item_page_lists_photos(self):
        photo = self.stage()
        response = self.client_http.get(self.item.get_absolute_url())
        self.assertContains(response, reverse("archive:photo_file", args=[photo.pk]))
        self.assertContains(response, reverse("archive:photo_upload", args=[photo.pk]))
        self.assertContains(response, 'accept="image/*"')

    def test_upload_endpoint_returns_json(self):
        photo = self.stage()
        with mock.patch.object(photos, "get_drive_client", return_value=self.client):
            response = self.client_http.post(
                reverse("archive:photo_upload", args=[photo.pk])
            )
        data = response.json()
        photo.refresh_from_db()
        self.assertEqual(
            data,
            {
                "id": photo.pk,
                "status": "uploaded",
                "upload_error": "",
                "drive_url": photo.drive_url,
            },
        )

    def test_upload_endpoint_reports_failure(self):
        photo = self.stage()
        empty = dict.fromkeys(DRIVE_SETTINGS, "")
        with (
            override_settings(GOOGLE_DRIVE=empty),
            self.assertLogs("archive.photos", level="ERROR"),
        ):
            data = self.client_http.post(
                reverse("archive:photo_upload", args=[photo.pk])
            ).json()
        self.assertEqual(data["status"], "failed")
        self.assertIn("not configured", data["upload_error"])

    def test_upload_endpoint_requires_post(self):
        photo = self.stage()
        response = self.client_http.get(
            reverse("archive:photo_upload", args=[photo.pk])
        )
        self.assertEqual(response.status_code, 405)

    def test_file_served_from_staging(self):
        photo = self.stage(data=b"staged-bytes")
        response = self.client_http.get(reverse("archive:photo_file", args=[photo.pk]))
        self.assertEqual(b"".join(response.streaming_content), b"staged-bytes")
        self.assertEqual(response["Content-Type"], "image/jpeg")

    def test_file_streamed_from_drive_once_uploaded(self):
        photo = photos.upload_photo(self.stage(), self.client)
        with mock.patch("archive.views.get_drive_client", return_value=self.client):
            response = self.client_http.get(
                reverse("archive:photo_file", args=[photo.pk])
            )
            self.assertEqual(b"".join(response.streaming_content), b"drive-bytes")
        self.assertEqual(response["Cache-Control"], "private, max-age=86400")

    def test_file_404_when_unavailable(self):
        photo = self.stage()
        Path(photo.staged_file.path).unlink()
        response = self.client_http.get(reverse("archive:photo_file", args=[photo.pk]))
        self.assertEqual(response.status_code, 404)

    def test_file_404_when_drive_not_configured(self):
        photo = photos.upload_photo(self.stage(), self.client)
        empty = dict.fromkeys(DRIVE_SETTINGS, "")
        with override_settings(GOOGLE_DRIVE=empty):
            response = self.client_http.get(
                reverse("archive:photo_file", args=[photo.pk])
            )
        self.assertEqual(response.status_code, 404)

    @property
    def client_http(self):
        return Client()


class DeletePhotoTests(PhotoTestCase):
    def delete(self, photo):
        with (
            mock.patch.object(photos, "get_drive_client", return_value=self.client),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return Client().post(reverse("archive:photo_delete", args=[photo.pk]))

    def test_pending_photo_and_staged_file_removed_without_drive(self):
        photo = self.stage()
        with mock.patch.object(photos, "get_drive_client") as get_client:
            with self.captureOnCommitCallbacks(execute=True):
                response = Client().post(
                    reverse("archive:photo_delete", args=[photo.pk])
                )
        self.assertEqual(response.json(), {"deleted": photo.pk})
        get_client.assert_not_called()
        self.assertFalse(Photo.objects.exists())
        self.assertEqual(self.staged_names(), [])

    def test_uploaded_photo_is_trashed_in_drive(self):
        photo = photos.upload_photo(self.stage(), self.client)
        self.assertEqual(self.delete(photo).status_code, 200)
        self.assertTrue(self.client.files[photo.drive_file_id]["trashed"])
        self.assertFalse(Photo.objects.exists())
        self.assertEqual(self.delete(photo).status_code, 404)
        photos.delete_photo(photo)  # Already gone: nothing to do.

    def test_failed_upload_that_reached_drive_is_trashed(self):
        self.client.lose_response = True
        with self.assertLogs("archive.photos", level="ERROR"):
            photo = photos.upload_photo(self.stage(), self.client)
        self.assertEqual(photo.status, Photo.Status.FAILED)
        self.assertEqual(self.delete(photo).status_code, 200)
        self.assertTrue(self.client.files[photo.drive_file_id]["trashed"])

    def test_drive_failure_keeps_photo(self):
        photo = photos.upload_photo(self.stage(), self.client)
        self.client.fail_upload = OSError("offline")
        with self.assertLogs("archive.views", level="ERROR"):
            response = self.delete(photo)
        self.assertEqual(response.status_code, 502)
        self.assertIn("not deleted", response.json()["error"])
        self.assertIn("Could not reach Google Drive", response.json()["error"])
        self.assertTrue(Photo.objects.filter(pk=photo.pk).exists())
        self.assertFalse(self.client.files[photo.drive_file_id]["trashed"])

    def test_refused_while_uploading_unless_stale(self):
        photo = self.stage()
        Photo.objects.filter(pk=photo.pk).update(
            status=Photo.Status.UPLOADING, upload_started_at=timezone.now()
        )
        response = self.delete(photo)
        self.assertEqual(response.status_code, 409)
        self.assertIn("uploading", response.json()["error"])
        self.assertEqual(self.staged_names(), [photo.staged_file.name])
        Photo.objects.filter(pk=photo.pk).update(
            upload_started_at=timezone.now()
            - datetime.timedelta(minutes=photos.STALE_UPLOAD_MINUTES + 1)
        )
        self.assertEqual(self.delete(photo).status_code, 200)

    def test_upload_racing_a_delete_is_404(self):
        photo = self.stage()
        with mock.patch("archive.views.upload_photo", side_effect=Photo.DoesNotExist):
            response = Client().post(reverse("archive:photo_upload", args=[photo.pk]))
        self.assertEqual(response.status_code, 404)

    def test_item_page_has_delete_button(self):
        photo = self.stage()
        response = Client().get(self.item.get_absolute_url())
        self.assertContains(response, reverse("archive:photo_delete", args=[photo.pk]))
        self.assertContains(response, "data-delete")

    def test_requires_post(self):
        photo = self.stage()
        response = Client().get(reverse("archive:photo_delete", args=[photo.pk]))
        self.assertEqual(response.status_code, 405)


class UploadPendingCommandTests(PhotoTestCase):
    def test_uploads_pending_failed_and_stale(self):
        pending, failed, stale, done = (self.stage(data=bytes([i])) for i in range(4))
        Photo.objects.filter(pk=failed.pk).update(status=Photo.Status.FAILED)
        old = timezone.now() - datetime.timedelta(
            minutes=photos.STALE_UPLOAD_MINUTES + 1
        )
        Photo.objects.filter(pk=stale.pk).update(
            status=Photo.Status.UPLOADING, upload_started_at=old
        )
        photos.upload_photo(done, self.client)
        out = StringIO()
        with mock.patch.object(photos, "get_drive_client", return_value=self.client):
            call_command("upload_pending", stdout=out)
        self.assertIn("3 uploaded, 0 failed, 0 skipped.", out.getvalue())
        self.assertFalse(photos.pending_photos().exists())
        self.assertEqual(self.staged_names(), [])

    def test_reports_failures(self):
        self.stage()
        empty = dict.fromkeys(DRIVE_SETTINGS, "")
        out, err = StringIO(), StringIO()
        with (
            override_settings(GOOGLE_DRIVE=empty),
            self.assertLogs("archive.photos", level="ERROR"),
        ):
            call_command("upload_pending", stdout=out, stderr=err)
        self.assertIn("0 uploaded, 1 failed", out.getvalue())
        self.assertIn("not configured", err.getvalue())


class BackupDatabaseTests(TransactionTestCase):
    # SQLite cannot back up a database held inside TestCase's open transaction.
    def setUp(self):
        staging = tempfile.TemporaryDirectory()
        self.addCleanup(staging.cleanup)
        self.staging = Path(staging.name)
        overrides = override_settings(
            HEIRLOOM_STAGING_DIR=self.staging, GOOGLE_DRIVE=DRIVE_SETTINGS
        )
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.client = FakeDriveClient()
        self.item = Item(
            title="Letter", person=Person.objects.create(first_name="Anna")
        )
        self.item.save_with_people()

    def run_backup(self, *args):
        out = StringIO()
        with mock.patch.object(backup_database, "get_drive_client") as get_client:
            get_client.return_value = self.client
            call_command("backup_database", *args, stdout=out)
        return out.getvalue()

    def local_backups(self):
        folder = self.staging / "backups"
        return sorted(folder.iterdir()) if folder.exists() else []

    def drive_backups(self):
        return [
            f
            for f in self.client.files.values()
            if f.get("appProperties") == backup_database.FILE_PROPERTIES
        ]

    def test_upload_deletes_local_copy_and_reports_link(self):
        output = self.run_backup()
        self.assertEqual(self.local_backups(), [])
        [uploaded] = self.drive_backups()
        self.assertRegex(uploaded["name"], r"^heirloom-db-\d{8}-\d{6}\.sqlite3$")
        self.assertIn(uploaded["name"], output)
        self.assertIn("drive.google.com/file/d/", output)

    def test_backups_folder_is_reused(self):
        self.run_backup()
        self.run_backup()
        folders = [
            f
            for f in self.client.files.values()
            if f.get("appProperties") == backup_database.FOLDER_PROPERTIES
        ]
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0]["parents"], ["root"])
        self.assertEqual(len(self.drive_backups()), 2)
        self.assertTrue(
            all(f["parents"] == [folders[0]["id"]] for f in self.drive_backups())
        )

    def test_failure_keeps_local_copy_and_exits_non_zero(self):
        self.client.fail_upload = OSError("down")
        with self.assertRaises(CommandError) as raised:
            self.run_backup()
        [kept] = self.local_backups()
        self.assertIn(str(kept), str(raised.exception))
        self.assertIn("Could not reach Google Drive", str(raised.exception))
        self.assertEqual(self.drive_backups(), [])

    def test_mismatch_keeps_local_copy(self):
        self.client.corrupt = True
        with self.assertRaisesMessage(CommandError, "does not match"):
            self.run_backup()
        self.assertEqual(len(self.local_backups()), 1)

    def test_not_configured_keeps_local_copy(self):
        with override_settings(GOOGLE_DRIVE=dict.fromkeys(DRIVE_SETTINGS, "")):
            with self.assertRaisesMessage(CommandError, "not configured"):
                self.run_backup()
        self.assertEqual(len(self.local_backups()), 1)

    def test_local_only_copy_is_a_valid_database(self):
        output = self.run_backup("--local-only")
        self.assertEqual(self.drive_backups(), [])
        [path] = self.local_backups()
        self.assertIn(str(path), output)
        copy = sqlite3.connect(path)
        self.addCleanup(copy.close)
        titles = [r[0] for r in copy.execute("select title from archive_item")]
        self.assertEqual(titles, [self.item.title])


class NeedsAttentionTests(PhotoTestCase):
    def make_received_capture(self, item):
        session = CaptureSession.objects.create(status=CaptureSession.Status.CONNECTED)
        return Capture.objects.create(
            session=session, item=item, status=Capture.Status.RECEIVED
        )

    def test_home_annotations(self):
        clean = self.make_item(title="Clean")
        photos.upload_photo(self.stage(clean), self.client)
        self.stage(self.item)
        self.stage(self.item)
        self.make_received_capture(self.item)
        with self.assertNumQueries(8):
            response = Client().get(reverse("archive:home"))
        by_title = {i.title: i for i in response.context["page"].object_list}
        self.assertEqual(by_title["Clean"].photo_count, 1)
        self.assertEqual(by_title["Clean"].unfinished_photo_count, 0)
        self.assertEqual(by_title["Clean"].unreviewed_capture_count, 0)
        self.assertEqual(by_title["Letter"].photo_count, 2)
        self.assertEqual(by_title["Letter"].unfinished_photo_count, 2)
        self.assertEqual(by_title["Letter"].unreviewed_capture_count, 1)
        self.assertContains(response, "bi-exclamation-triangle-fill", count=1)

    def test_home_annotations_with_search_joins(self):
        self.stage(self.item)
        response = Client().get(reverse("archive:home"), {"q": "Anna"})
        [item] = response.context["page"].object_list
        self.assertEqual(item.photo_count, 1)

    def test_page_lists_problems_grouped_by_item(self):
        failed = self.stage(self.item)
        Photo.objects.filter(pk=failed.pk).update(
            status=Photo.Status.FAILED, upload_error="Drive said no"
        )
        stale = self.stage(self.item)
        old = timezone.now() - datetime.timedelta(
            minutes=photos.STALE_UPLOAD_MINUTES + 1
        )
        Photo.objects.filter(pk=stale.pk).update(
            status=Photo.Status.UPLOADING, upload_started_at=old
        )
        fresh = self.stage(self.item)
        Photo.objects.filter(pk=fresh.pk).update(
            status=Photo.Status.UPLOADING, upload_started_at=timezone.now()
        )
        done = self.stage(self.item)
        photos.upload_photo(done, self.client)
        other = self.make_item(title="Other")
        self.make_received_capture(other)

        response = Client().get(reverse("archive:attention"))
        self.assertEqual(response.status_code, 200)
        groups = response.context["groups"]
        self.assertEqual([g["item"] for g in groups], [self.item, other])
        letter = next(g for g in groups if g["item"] == self.item)
        self.assertEqual({p.pk for p in letter["photos"]}, {failed.pk, stale.pk})
        self.assertEqual(
            [len(g["captures"]) for g in groups if g["item"] == other], [1]
        )
        self.assertContains(response, "Drive said no")
        self.assertContains(response, "Retry all uploads")
        self.assertContains(response, self.item.get_absolute_url())

    def test_empty_page(self):
        response = Client().get(reverse("archive:attention"))
        self.assertContains(response, "Everything is uploaded and reviewed")
        self.assertNotContains(response, "Retry all uploads")

    def test_navbar_badge_counts_photos_and_captures(self):
        response = Client().get(reverse("archive:home"))
        self.assertEqual(response.context["attention_count"], 0)
        self.assertNotContains(response, "badge text-bg-danger")
        self.stage(self.item)
        self.make_received_capture(self.item)
        with self.assertNumQueries(8):
            response = Client().get(reverse("archive:home"))
        self.assertEqual(response.context["attention_count"], 2)
        self.assertContains(response, "badge text-bg-danger")

    def test_context_processor_uses_two_queries(self):
        with self.assertNumQueries(2):
            self.assertEqual(
                context_processors.attention(RequestFactory().get("/")),
                {"attention_count": 0},
            )


class StaticServingTests(SimpleTestCase):
    @override_settings(DEBUG=False)
    def test_vendored_asset_served_with_debug_off(self):
        handler = StaticFilesHandler(WSGIHandler())
        request = RequestFactory().get(static("archive/vendor/cash-8.1.5/cash.min.js"))
        response = handler.get_response(request)
        self.assertEqual(response.status_code, 200)
        response.close()
