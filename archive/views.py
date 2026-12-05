import logging

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    JsonResponse,
    StreamingHttpResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .drive import DriveNotConfigured, get_drive_client
from .forms import (
    AliasForm,
    ItemForm,
    ItemSearchForm,
    NameForm,
    PersonForm,
    PersonQuickForm,
)
from .models import (
    Alias,
    Capture,
    DocumentType,
    Item,
    Language,
    Location,
    Person,
    Photo,
)
from .photos import (
    DRIVE_ERRORS,
    PhotoDeleteError,
    PhotoStagingError,
    _describe_error,
    delete_photo,
    pending_photos,
    stage_photo,
    upload_photo,
)

SEARCH_LIMIT = 20
MATCH_LIMIT = 10
PAGE_SIZE = 25


def _paginate(request, queryset):
    return Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))


def _query_without_page(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


@require_GET
def home(request):
    """Item list with search; an invalid search shows its errors and no items."""
    form = ItemSearchForm(request.GET)
    items = Item.objects.select_related("person", "document_type").prefetch_related(
        "associated_people", "languages"
    )
    if form.is_valid():
        items = form.filter(items)
    else:
        items = items.none()
    items = items.annotate(
        photo_count=Count("photos", distinct=True),
        unfinished_photo_count=Count(
            "photos", filter=~Q(photos__status=Photo.Status.UPLOADED), distinct=True
        ),
        unreviewed_capture_count=Count(
            "captures",
            filter=Q(captures__status=Capture.Status.RECEIVED),
            distinct=True,
        ),
    ).order_by(*Item._meta.ordering)
    context = {
        "form": form,
        "page": _paginate(request, items),
        "query": _query_without_page(request),
        "searching": any(request.GET.get(k) for k in form.fields),
    }
    return render(request, "archive/home.html", context)


@require_GET
def attention(request):
    """Photos that are not safely uploaded and captures awaiting review."""
    groups = {}

    def group(item):
        return groups.setdefault(item.pk, {"item": item, "photos": [], "captures": []})

    for photo in pending_photos().select_related("item"):
        group(photo.item)["photos"].append(photo)
    # Test photos from the Connect phone page are never uploaded.
    captures = Capture.objects.filter(
        status=Capture.Status.RECEIVED, item__isnull=False
    )
    for capture in captures.select_related("item").order_by("requested_at"):
        group(capture.item)["captures"].append(capture)
    ordered = sorted(groups.values(), key=lambda g: (g["item"].title, g["item"].pk))
    context = {
        "groups": ordered,
        "photo_count": sum(len(g["photos"]) for g in ordered),
    }
    return render(request, "archive/attention.html", context)


@require_GET
def person_list(request):
    q = request.GET.get("q", "").strip()
    people = Person.objects.search(q) if q else Person.objects.all()
    people = (
        people.prefetch_related("aliases")
        .annotate(
            primary_count=Count("items", distinct=True),
            associated_count=Count("associated_items", distinct=True),
        )
        .order_by(*Person._meta.ordering)
    )
    context = {
        "q": q,
        "page": _paginate(request, people),
        "query": _query_without_page(request),
    }
    return render(request, "archive/person_list.html", context)


def _person_page(request, person, person_form=None, status=200):
    context = {
        "person": person,
        "person_form": person_form or PersonForm(instance=person),
        "alias_form": AliasForm(auto_id="new-alias-%s"),
        "aliases": person.aliases.all(),
        "primary_items": person.items.select_related("document_type"),
        "associated_items": person.associated_items.select_related("document_type"),
    }
    return render(request, "archive/person.html", context, status=status)


@require_http_methods(["GET", "POST"])
def person_detail(request, pk):
    person = get_object_or_404(Person, pk=pk)
    if request.method == "POST":
        form = PersonForm(request.POST, instance=person)
        if form.is_valid():
            form.save()
            messages.success(request, "Person saved.")
            return redirect(person)
        return _person_page(request, person, person_form=form, status=400)
    return _person_page(request, person)


def _alias_error(request, person, form):
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)
    return redirect(person)


@require_POST
def alias_add(request, pk):
    person = get_object_or_404(Person, pk=pk)
    form = AliasForm(request.POST)
    if not form.is_valid():
        return _alias_error(request, person, form)
    form.instance.person = person
    form.save()
    messages.success(request, "Alias added.")
    return redirect(person)


@require_POST
def alias_update(request, pk):
    alias = get_object_or_404(Alias.objects.select_related("person"), pk=pk)
    form = AliasForm(request.POST, instance=alias)
    if not form.is_valid():
        return _alias_error(request, alias.person, form)
    form.save()
    messages.success(request, "Alias saved.")
    return redirect(alias.person)


@require_POST
def alias_delete(request, pk):
    alias = get_object_or_404(Alias.objects.select_related("person"), pk=pk)
    alias.delete()
    messages.success(request, "Alias removed.")
    return redirect(alias.person)


logger = logging.getLogger(__name__)


def _item_page(request, form=None, item=None):
    context = {"item": item, "form": form}
    if form is not None:
        context["person_form"] = PersonQuickForm(auto_id="new-person-%s")
    return render(request, "archive/item.html", context)


@require_GET
def capture_connect(request):
    return render(request, "archive/capture_connect.html")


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
            "associated_people", "languages", "locations"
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
    form = NameForm(request.POST, max_length=model._meta.get_field("name").max_length)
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
def location_search(request):
    return _name_search(request, Location)


@require_POST
def location_create(request):
    return _name_create(request, Location)


@require_GET
def document_type_search(request):
    return _name_search(request, DocumentType)


@require_POST
def document_type_create(request):
    return _name_create(request, DocumentType)


@require_POST
def photo_stage(request, pk):
    item = get_object_or_404(Item, pk=pk)
    files = request.FILES.getlist("photos")
    if not files:
        messages.error(request, "Choose at least one photo.")
    staged = 0
    for uploaded_file in files:
        try:
            stage_photo(item, uploaded_file)
            staged += 1
        except PhotoStagingError as error:
            messages.error(request, str(error))
    if staged:
        messages.success(request, f"Added {staged} photo{'s' if staged != 1 else ''}.")
    return redirect(item)


def _photo_json(photo):
    return {
        "id": photo.pk,
        "status": photo.status,
        "upload_error": photo.upload_error,
        "drive_url": photo.drive_url,
    }


@require_POST
def photo_upload(request, pk):
    photo = get_object_or_404(Photo.objects.select_related("item"), pk=pk)
    try:
        return JsonResponse(_photo_json(upload_photo(photo)))
    except Photo.DoesNotExist:
        raise Http404("This photo has been deleted.")


@require_POST
def photo_delete(request, pk):
    photo = get_object_or_404(Photo, pk=pk)
    try:
        delete_photo(photo)
    except PhotoDeleteError as error:
        return JsonResponse({"error": str(error)}, status=409)
    except DRIVE_ERRORS as error:
        logger.exception("Could not trash photo %s in Drive", photo.pk)
        message = _describe_error(error, "deleting")
        return JsonResponse(
            {"error": f"The photo was not deleted. {message}"}, status=502
        )
    return JsonResponse({"deleted": photo.pk})


@require_GET
def photo_file(request, pk):
    photo = get_object_or_404(Photo, pk=pk)
    content_type = photo.content_type or "application/octet-stream"
    if photo.staged_file:
        try:
            return FileResponse(photo.staged_file.open("rb"), content_type=content_type)
        except FileNotFoundError:
            pass
    if photo.status != Photo.Status.UPLOADED or not photo.drive_file_id:
        raise Http404("This photo has no file available.")
    try:
        upstream = get_drive_client().open_media(photo.drive_file_id)
    except DriveNotConfigured:
        raise Http404("Google Drive is not configured.")
    except Exception:
        logger.exception("Could not fetch photo %s from Drive", photo.pk)
        return HttpResponse("Could not fetch the photo from Google Drive.", status=502)

    def stream():
        try:
            yield from upstream.iter_content(chunk_size=64 * 1024)
        finally:
            upstream.close()

    response = StreamingHttpResponse(stream(), content_type=content_type)
    # A photo's content never changes once uploaded.
    response["Cache-Control"] = "private, max-age=86400"
    return response
