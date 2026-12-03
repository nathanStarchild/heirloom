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
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from .dates import date_bounds, format_partial_date, validate_partial_date
from .forms import ItemForm
from .models import NO_PERSON_MESSAGE, DocumentType, Item, Language, Person, Photo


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
        letter = DocumentType.objects.create(name="Letter")
        form = ItemForm(
            data=self.data(
                associated_people=[self.bob.pk],
                languages=[english.pk],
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
        self.assertNotContains(response, "<form")
        self.assertContains(response, reverse("archive:item_edit", args=[item.pk]))

    def test_detail_shows_metadata_read_only(self):
        item = self.make_item(
            title="Passport",
            date_year=1950,
            date_month=3,
            location="Riga",
            document_type=DocumentType.objects.create(name="Passport"),
        )
        item.associated_people.add(self.bob)
        item.languages.add(Language.objects.create(name="Latvian"))
        response = self.client.get(item.get_absolute_url())
        for text in ["Passport", "1950-03", "Riga", "Latvian", "Anna Smith", "Bob"]:
            self.assertContains(response, text)
        self.assertContains(response, "Photo capture will be added")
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
        for name in ["person_create", "language_create", "document_type_create"]:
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
        a = self.make_item(title="Letter", transcription="Dear Mam", location="Cardiff")
        a.languages.add(welsh)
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

    def test_associated_date_range(self):
        self.make_item(title="Copy", date_year=2000, associated_date_year=1900)
        self.assertEqual(
            self.search(associated_date_from="1899", associated_date_to="1900"),
            ["Copy"],
        )
        self.assertEqual(self.search(associated_date_from="2000"), [])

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
