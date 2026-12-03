from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import ItemForm, NameForm, PersonQuickForm
from .models import DocumentType, Item, Language, Person

SEARCH_LIMIT = 20
MATCH_LIMIT = 10


def home(request):
    return render(request, "archive/home.html")


def _item_page(request, form=None, item=None):
    context = {"item": item, "form": form}
    if form is not None:
        context["person_form"] = PersonQuickForm(auto_id="new-person-%s")
    return render(request, "archive/item.html", context)


@require_http_methods(["GET", "POST"])
def item_create(request):
    if request.method == "POST":
        form = ItemForm(request.POST)
        if form.is_valid():
            item = form.save()
            messages.success(request, "Item created.")
            return redirect(item)
    else:
        form = ItemForm()
    return _item_page(request, form=form)


@require_GET
def item_detail(request, pk):
    item = get_object_or_404(
        Item.objects.select_related("person", "document_type").prefetch_related(
            "associated_people", "languages"
        ),
        pk=pk,
    )
    return _item_page(request, item=item)


@require_http_methods(["GET", "POST"])
def item_edit(request, pk):
    item = get_object_or_404(Item, pk=pk)
    if request.method == "POST":
        form = ItemForm(request.POST, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, "Item saved.")
            return redirect(item)
    else:
        form = ItemForm(instance=item)
    return _item_page(request, form=form, item=item)


def _person_option(person):
    return {
        "id": person.pk,
        "text": str(person),
        "aliases": ", ".join(alias.name for alias in person.aliases.all()),
    }


def _form_errors(form):
    return JsonResponse({"errors": form.errors.get_json_data()}, status=400)


@require_GET
def person_search(request):
    people = Person.objects.search(request.GET.get("q", "")).prefetch_related(
        "aliases"
    )[:SEARCH_LIMIT]
    return JsonResponse({"results": [_person_option(p) for p in people]})


@require_POST
def person_create(request):
    """Create a person, first returning possible matches unless confirmed."""
    form = PersonQuickForm(request.POST)
    if not form.is_valid():
        return _form_errors(form)
    if not form.cleaned_data["confirm"]:
        matches = Person.objects.possible_matches(
            form.cleaned_data["first_name"], form.cleaned_data["last_name"]
        ).prefetch_related("aliases")[:MATCH_LIMIT]
        if matches:
            return JsonResponse(
                {"matches": [_person_option(p) for p in matches]}, status=409
            )
    person = form.save()
    return JsonResponse(_person_option(person), status=201)


def _name_search(request, model):
    records = model.objects.filter(name__icontains=request.GET.get("q", "").strip())
    return JsonResponse(
        {"results": [{"id": r.pk, "text": r.name} for r in records[:SEARCH_LIMIT]]}
    )


def _name_create(request, model):
    """Create a named record, or return the existing one with that name."""
    form = NameForm(request.POST)
    if not form.is_valid():
        return _form_errors(form)
    name = form.cleaned_data["name"]
    record = model.objects.filter(name__iexact=name).first()
    created = record is None
    if created:
        record = model.objects.create(name=name)
    return JsonResponse(
        {"id": record.pk, "text": record.name}, status=201 if created else 200
    )


@require_GET
def language_search(request):
    return _name_search(request, Language)


@require_POST
def language_create(request):
    return _name_create(request, Language)


@require_GET
def document_type_search(request):
    return _name_search(request, DocumentType)


@require_POST
def document_type_create(request):
    return _name_create(request, DocumentType)
