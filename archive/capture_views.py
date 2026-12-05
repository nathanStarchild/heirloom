"""Views for the laptop capture panel and the phone camera page."""

import functools
import io
import json
import logging

import segno
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import capture as service
from .capture import CaptureError
from .models import Capture, CaptureSession, Item, Photo
from .views import _photo_json

logger = logging.getLogger(__name__)

PHONE_TOKEN_HEADER = "X-Phone-Token"
STATUS_LABELS = dict(CaptureSession.Status.choices)


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _session_json(request, session):
    if session is None:
        return None
    data = {
        "id": session.pk,
        "status": session.status,
        "status_label": STATUS_LABELS[session.status],
        "phone_user_agent": session.phone_user_agent,
        "phone_last_seen": session.phone_last_seen,
        "camera_error": session.camera_error,
        "camera_info": session.camera_info,
        "camera_lock": session.camera_lock,
        "camera_lock_request": session.camera_lock_request,
        "camera_lock_status": session.camera_lock_status,
        "lock_url": reverse("archive:capture_session_lock", args=[session.pk]),
        "approve_url": reverse("archive:capture_session_approve", args=[session.pk]),
        "deny_url": reverse("archive:capture_session_deny", args=[session.pk]),
        "end_url": reverse("archive:capture_session_end", args=[session.pk]),
    }
    if session.status == CaptureSession.Status.WAITING:
        url, local_only = service.join_url(request, session)
        data.update(
            join_url=url,
            localhost_warning=local_only,
            qr_url=reverse("archive:capture_session_qr", args=[session.pk]),
        )
    return data


def _capture_file_url(capture):
    if not capture.file:
        return ""
    url = reverse("archive:capture_file", args=[capture.pk])
    try:
        # Rotating rewrites the file, so its version makes the preview reload.
        version = service.staged_file_version(capture)
    except OSError:
        return url
    return f"{url}?v={version}"


def _capture_json(capture):
    if capture is None:
        return None
    return {
        "id": str(capture.pk),
        "status": capture.status,
        "error": capture.error,
        "width": capture.width,
        "height": capture.height,
        "size": capture.size,
        "method": capture.method,
        "rotation": capture.rotation,
        "test": capture.item_id is None,
        "file_url": _capture_file_url(capture),
        "accept_url": reverse("archive:capture_accept", args=[capture.pk]),
        "retake_url": reverse("archive:capture_retake", args=[capture.pk]),
        "discard_url": reverse("archive:capture_discard", args=[capture.pk]),
        "rotate_url": reverse("archive:capture_rotate", args=[capture.pk]),
    }


@require_POST
def session_start(request):
    session = service.start_session()
    return JsonResponse(
        {"session": _session_json(request, session), "capture": None}, status=201
    )


@require_GET
def session_state(request):
    session = service.current_session()
    capture = None
    item_id = request.GET.get("item", "")
    if item_id.isdigit():
        item = Item.objects.filter(pk=int(item_id)).first()
        capture = service.latest_capture(item) if item else None
    elif not item_id:
        # The Connect phone page shows test photos.
        capture = service.latest_test_capture()
    return JsonResponse(
        {
            "session": _session_json(request, session),
            "capture": _capture_json(capture),
        }
    )


def _session_action(request, pk, action):
    session = get_object_or_404(CaptureSession, pk=pk)
    service.refresh_session(session)
    if not action(session):
        return _error("That is no longer possible for this session.", 409)
    session.refresh_from_db()
    return JsonResponse({"session": _session_json(request, session)})


@require_POST
def session_approve(request, pk):
    return _session_action(request, pk, service.approve)


@require_POST
def session_deny(request, pk):
    return _session_action(request, pk, service.deny)


@require_POST
def session_end(request, pk):
    return _session_action(request, pk, service.end)


@require_POST
def session_lock(request, pk):
    locked = request.POST.get("locked", "")
    if locked not in ("true", "false"):
        return _error("Choose whether to lock the camera.", 400)
    return _session_action(
        request, pk, lambda session: service.set_camera_lock(session, locked == "true")
    )


@require_POST
def capture_test(request):
    try:
        capture = service.request_test_capture()
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"capture": _capture_json(capture)}, status=201)


@require_GET
def session_qr(request, pk):
    session = get_object_or_404(
        CaptureSession, pk=pk, status=CaptureSession.Status.WAITING
    )
    url, _ = service.join_url(request, session)
    buffer = io.BytesIO()
    segno.make(url, error="m").save(
        buffer, kind="svg", scale=6, border=2, xmldecl=False
    )
    response = HttpResponse(buffer.getvalue(), content_type="image/svg+xml")
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def capture_create(request, pk):
    item = get_object_or_404(Item, pk=pk)
    try:
        capture = service.request_capture(item)
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"capture": _capture_json(capture)}, status=201)


@never_cache
@require_GET
def capture_file(request, pk):
    capture = get_object_or_404(Capture, pk=pk)
    if capture.status != Capture.Status.RECEIVED or not capture.file:
        raise Http404("This capture has no file.")
    try:
        return FileResponse(capture.file.open("rb"), content_type=capture.content_type)
    except FileNotFoundError:
        raise Http404("This capture has no file.")


def _photo_response_json(photo):
    data = _photo_json(photo)
    data.update(
        name=photo.title or photo.original_filename,
        upload_url=reverse("archive:photo_upload", args=[photo.pk]),
        delete_url=reverse("archive:photo_delete", args=[photo.pk]),
        file_url=reverse("archive:photo_file", args=[photo.pk]),
    )
    return data


@require_POST
def capture_accept(request, pk):
    capture = get_object_or_404(Capture, pk=pk)
    title = request.POST.get("title", "").strip()[
        : Photo._meta.get_field("title").max_length
    ]
    try:
        photo = service.accept(capture, title=title)
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"photo": _photo_response_json(photo)})


@require_POST
def capture_retake(request, pk):
    capture = get_object_or_404(Capture, pk=pk)
    try:
        new = service.retake(capture)
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"capture": _capture_json(new)}, status=201)


@require_POST
def capture_rotate(request, pk):
    capture = get_object_or_404(Capture, pk=pk)
    direction = request.POST.get("direction", "")
    if direction not in ("clockwise", "anticlockwise"):
        return _error("Choose clockwise or anticlockwise.", 400)
    try:
        capture = service.rotate(capture, clockwise=direction == "clockwise")
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"capture": _capture_json(capture)})


@require_POST
def capture_discard(request, pk):
    capture = get_object_or_404(Capture, pk=pk)
    try:
        service.discard(capture)
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"capture": None})


# Phone side. The phone sends its token in a header rather than a cookie, so
# these views are exempt from CSRF checks. They are never cached: the poll URL
# is shared by every session, and Chrome caches a bare 410 Gone indefinitely.


@never_cache
@require_GET
def phone_page(request, join_token):
    session = CaptureSession.objects.filter(join_token=join_token).first()
    if session:
        session = service.refresh_session(session)
    context = {
        "join_token": join_token,
        "session_over": session is None
        or session.status in CaptureSession.FINAL_STATUSES,
    }
    return render(request, "archive/phone.html", context)


@csrf_exempt
@never_cache
@require_POST
def phone_join(request, join_token):
    session = CaptureSession.objects.filter(join_token=join_token).first()
    if session:
        session = service.refresh_session(session)
    if session is None or session.status in CaptureSession.FINAL_STATUSES:
        return _error(
            "This session has ended; ask the operator to start a new one.", 410
        )
    token = service.join(session, request.META.get("HTTP_USER_AGENT", ""))
    if token is None:
        return _error("This session already has a phone.", 409)
    return JsonResponse({"phone_token": token, "state": "join_requested"})


def phone_required(view):
    """Require a valid phone token; final sessions answer 410 Gone."""

    @csrf_exempt
    @never_cache
    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        token = request.headers.get(PHONE_TOKEN_HEADER, "")
        session = service.session_for_phone_token(token)
        if session is None:
            return _error("Not authorised.", 403)
        session = service.refresh_session(session)
        if session.status in CaptureSession.FINAL_STATUSES:
            return JsonResponse(
                {
                    "state": session.status,
                    "error": "This session has ended; ask the operator to start "
                    "a new one.",
                },
                status=410,
            )
        return view(request, session, *args, **kwargs)

    return wrapper


@phone_required
@require_GET
def phone_poll(request, session):
    service.touch(session)
    capture = service.outstanding_capture(session)
    requested = capture and capture.status == Capture.Status.REQUESTED
    return JsonResponse(
        {
            "state": session.status,
            "capture_id": str(capture.pk) if requested else None,
            "camera_lock": {
                "locked": session.camera_lock,
                "request": session.camera_lock_request,
            },
        }
    )


@phone_required
@require_POST
def phone_status(request, session):
    try:
        body = json.loads(request.body or b"{}")
        info = body.get("camera_info")
        lock = body.get("camera_lock")
        error = body.get("camera_error")
        error = None if error is None else str(error)
        for value in (info, lock):
            if value is not None and not isinstance(value, dict):
                raise ValueError("camera details must be objects")
    except (ValueError, AttributeError):
        return _error("Invalid status report.", 400)
    for value in (info, lock):
        if value is not None and len(json.dumps(value)) > service.MAX_CAMERA_INFO_BYTES:
            return _error("Camera information is too large.", 400)
    if session.status != CaptureSession.Status.CONNECTED:
        return _error("The phone has not been approved yet.", 409)
    service.update_camera(session, info=info, error=error, lock_status=lock)
    return JsonResponse({"ok": True})


def _phone_capture(session, pk):
    return get_object_or_404(Capture, pk=pk, session=session)


@phone_required
@require_POST
def phone_capture_start(request, session, pk):
    capture = _phone_capture(session, pk)
    if not service.start_taking(capture):
        capture.refresh_from_db()
        if capture.status != Capture.Status.TAKING:
            return _error("This photo is no longer requested.", 409)
    return JsonResponse({"ok": True})


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 1_000_000 else None


@phone_required
@require_POST
def phone_capture_upload(request, session, pk):
    capture = _phone_capture(session, pk)
    image = request.FILES.get("image")
    width = _positive_int(request.POST.get("width"))
    height = _positive_int(request.POST.get("height"))
    method = request.POST.get("method", "")
    if image is None or width is None or height is None:
        return _error("The photo, width and height are required.", 400)
    if method not in Capture.Method.values:
        return _error("Unknown capture method.", 400)
    try:
        service.receive(capture, image, width, height, method)
    except CaptureError as error:
        return _error(str(error), 409)
    return JsonResponse({"ok": True})


@phone_required
@require_POST
def phone_capture_error(request, session, pk):
    capture = _phone_capture(session, pk)
    message = request.POST.get("error", "").strip() or "The phone could not take it."
    if not service.fail(capture, message):
        return _error("This photo is no longer expected.", 409)
    return JsonResponse({"ok": True})
