import datetime
import json
import re

from django import forms
from django.contrib import messages
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from .dates import date_bounds, format_partial_date, validate_partial_date
from .models import DocumentType, Item, Language, Person, Photo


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

    def test_bulk_paths(self):
        item = self.make_item(date_year=1950)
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
