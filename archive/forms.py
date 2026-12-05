from django import forms
from django.db import transaction
from django.urls import reverse

from .dates import date_bounds, parse_partial_date
from .models import Alias, DocumentType, Item, Language, Location, Person


class PickerMixin:
    """A Tom Select picker that loads its choices from a search endpoint.

    Only the selected options are rendered, so the page does not list every
    record; choices are still validated against the field's queryset.
    """

    template_name = "archive/includes/picker.html"

    def __init__(self, search_url, create_url, create_kind="name", attrs=None):
        super().__init__(attrs)
        self.search_url = search_url
        self.create_url = create_url
        self.create_kind = create_kind

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["attrs"].update(
            {
                "data-picker": True,
                "data-search-url": reverse(self.search_url),
                "data-create-url": reverse(self.create_url),
                "data-create-kind": self.create_kind,
            }
        )
        return context

    def optgroups(self, name, value, attrs=None):
        ids = list(dict.fromkeys(str(v) for v in value if v not in ("", None)))
        valid_ids = [v for v in ids if v.isdigit()]
        selected = {
            str(obj.pk): obj for obj in self.choices.queryset.filter(pk__in=valid_ids)
        }
        options = []
        if not self.allow_multiple_selected:
            options.append(self.create_option(name, "", "", not selected, 0, attrs))
        for pk in ids:
            if pk in selected:
                label = self.choices.field.label_from_instance(selected[pk])
                options.append(
                    self.create_option(name, pk, label, True, len(options), attrs)
                )
        return [(None, options, 0)]


class PickerSelect(PickerMixin, forms.Select):
    pass


class PickerSelectMultiple(PickerMixin, forms.SelectMultiple):
    pass


def _date_widgets(prefix):
    return {
        **_partial_date_widgets(prefix),
        **_partial_date_widgets(f"{prefix}_end"),
    }


def _date_labels(prefix):
    return {
        f"{prefix}{end}_{part}": f"{label}{part}".capitalize()
        for end, label in (("", ""), ("_end", "end "))
        for part in ("year", "month", "day")
    }


def _partial_date_widgets(prefix):
    return {
        f"{prefix}_year": forms.NumberInput(
            attrs={"min": 1, "max": 9999, "placeholder": "YYYY"}
        ),
        f"{prefix}_month": forms.NumberInput(
            attrs={"min": 1, "max": 12, "placeholder": "MM"}
        ),
        f"{prefix}_day": forms.NumberInput(
            attrs={"min": 1, "max": 31, "placeholder": "DD"}
        ),
    }


class ItemForm(forms.ModelForm):
    class Meta:
        model = Item
        fields = [
            "title",
            "person",
            "associated_people",
            "date_year",
            "date_month",
            "date_day",
            "date_end_year",
            "date_end_month",
            "date_end_day",
            "associated_date_year",
            "associated_date_month",
            "associated_date_day",
            "associated_date_end_year",
            "associated_date_end_month",
            "associated_date_end_day",
            "document_type",
            "languages",
            "locations",
            "description",
            "transcription",
            "translation",
            "notes",
        ]
        labels = {
            "person": "Primary person",
            "associated_people": "Associated people",
            **_date_labels("date"),
            **_date_labels("associated_date"),
            "locations": "Locations",
        }
        widgets = {
            "person": PickerSelect(
                "archive:person_search", "archive:person_create", "person"
            ),
            "associated_people": PickerSelectMultiple(
                "archive:person_search", "archive:person_create", "person"
            ),
            "document_type": PickerSelect(
                "archive:document_type_search", "archive:document_type_create"
            ),
            "languages": PickerSelectMultiple(
                "archive:language_search", "archive:language_create"
            ),
            "locations": PickerSelectMultiple(
                "archive:location_search", "archive:location_create"
            ),
            **_date_widgets("date"),
            **_date_widgets("associated_date"),
            "description": forms.Textarea(attrs={"rows": 3}),
            "transcription": forms.Textarea(attrs={"rows": 5}),
            "translation": forms.Textarea(attrs={"rows": 5}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        cleaned_data = super().clean()
        # Skip when either people field already failed its own validation.
        if "person" in cleaned_data and "associated_people" in cleaned_data:
            try:
                Item.validate_people(
                    cleaned_data["person"], cleaned_data["associated_people"]
                )
            except forms.ValidationError as error:
                self.add_error(None, error)
        return cleaned_data

    def save(self):
        """Save the item and its relationships together; always commits."""
        item = super().save(commit=False)
        with transaction.atomic():
            item.save_with_people(self.cleaned_data["associated_people"])
            item.languages.set(self.cleaned_data["languages"])
            item.locations.set(self.cleaned_data["locations"])
        return item


class PersonQuickForm(forms.ModelForm):
    """Inline person creation from a picker: names only."""

    confirm = forms.BooleanField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Person
        fields = ["first_name", "last_name"]


class NameForm(forms.Form):
    """Inline creation of a language, location or document type."""

    name = forms.CharField(max_length=100)

    def __init__(self, *args, max_length=100, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"] = forms.CharField(max_length=max_length)


class PersonForm(forms.ModelForm):
    class Meta:
        model = Person
        fields = ["first_name", "last_name"]
        labels = {"first_name": "First name", "last_name": "Last name"}


class AliasForm(forms.ModelForm):
    class Meta:
        model = Alias
        fields = ["name"]


class PartialDateRangeField(forms.CharField):
    """A search bound entered as YYYY, YYYY-MM or YYYY-MM-DD.

    Cleans to (earliest, latest) dates covering the entered precision, or None.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault(
            "widget",
            forms.TextInput(attrs={"placeholder": "YYYY, YYYY-MM or YYYY-MM-DD"}),
        )
        super().__init__(**kwargs)

    def clean(self, value):
        value = super().clean(value)
        if not value:
            return None
        try:
            return date_bounds(*parse_partial_date(value))
        except forms.ValidationError as error:
            raise forms.ValidationError(error.messages[0]) from error


class ItemSearchForm(forms.Form):
    q = forms.CharField(
        required=False,
        label="Search",
        widget=forms.TextInput(
            attrs={"placeholder": "Words, names, aliases, places, transcriptions…"}
        ),
    )
    document_type = forms.ModelChoiceField(
        DocumentType.objects.all(), required=False, empty_label="Any"
    )
    language = forms.ModelChoiceField(
        Language.objects.all(), required=False, empty_label="Any"
    )
    date_from = PartialDateRangeField(label="From")
    date_to = PartialDateRangeField(label="To")

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("date_from")
        end = cleaned_data.get("date_to")
        if start and end and start[0] > end[1]:
            self.add_error("date_to", "The end must not be before the start.")
        return cleaned_data

    def filter(self, items):
        """Apply the cleaned search criteria to an Item queryset."""
        data = self.cleaned_data
        if data.get("q"):
            items = items.search(data["q"])
        if data.get("document_type"):
            items = items.filter(document_type=data["document_type"])
        if data.get("language"):
            items = items.filter(languages=data["language"])
        start = data.get("date_from")
        end = data.get("date_to")
        items = items.date_overlaps(
            start[0] if start else None, end[1] if end else None
        )
        return items.distinct()
