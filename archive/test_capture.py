import io
import json
from datetime import timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from . import capture as service
from . import tests
from .models import Capture, CaptureSession, Photo
from .test_rotation import jpeg_bytes

PHONE_AGENT = "Mozilla/5.0 (Linux; Android 16; Pixel 10)"


class CaptureTestCase(tests.PhotoTestCase):
    def setUp(self):
        super().setUp()
        self.laptop = Client()
        self.phone = Client()

    def in_future(self, **delta):
        later = timezone.now() + timedelta(**delta)
        return mock.patch("django.utils.timezone.now", return_value=later)

    def connect(self):
        """Start a session and bring a phone to connected; returns the token."""
        self.session = service.start_session()
        self.token = service.join(self.session, PHONE_AGENT)
        service.approve(self.session)
        self.session.refresh_from_db()
        return self.token

    def phone_get(self, name, *args, token=None):
        return self.phone.get(
            reverse(name, args=args), HTTP_X_PHONE_TOKEN=token or self.token
        )

    def phone_post(self, name, *args, data=None, token=None, **extra):
        return self.phone.post(
            reverse(name, args=args),
            data or {},
            HTTP_X_PHONE_TOKEN=token or self.token,
            **extra,
        )

    def phone_upload(
        self, capture, data=b"\xff\xd8photo", content_type="image/jpeg", **fields
    ):
        fields.setdefault("width", 4000)
        fields.setdefault("height", 3000)
        fields.setdefault("method", "image_capture")
        return self.phone_post(
            "archive:phone_capture_upload",
            capture.pk,
            data={
                "image": SimpleUploadedFile("c", data, content_type=content_type),
                **fields,
            },
        )

    def take(self, item=None, data=b"\xff\xd8photo", content_type="image/jpeg"):
        """Request, start and upload a capture; returns it in received state."""
        capture = service.request_capture(item or self.item)
        self.phone_post("archive:phone_capture_start", capture.pk)
        response = self.phone_upload(capture, data=data, content_type=content_type)
        self.assertEqual(response.status_code, 200)
        capture.refresh_from_db()
        return capture


class SessionTests(CaptureTestCase):
    def test_start_ends_previous_session(self):
        first = service.start_session()
        second = service.start_session()
        first.refresh_from_db()
        self.assertEqual(first.status, CaptureSession.Status.ENDED)
        self.assertEqual(second.status, CaptureSession.Status.WAITING)
        self.assertEqual(
            CaptureSession.objects.filter(
                status__in=CaptureSession.ACTIVE_STATUSES
            ).count(),
            1,
        )

    def test_database_allows_only_one_active_session(self):
        service.start_session()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CaptureSession.objects.create()

    def test_start_endpoint_ends_previous(self):
        first = service.start_session()
        response = self.laptop.post(reverse("archive:capture_session_start"))
        self.assertEqual(response.status_code, 201)
        first.refresh_from_db()
        self.assertEqual(first.status, CaptureSession.Status.ENDED)
        self.assertEqual(response.json()["session"]["status"], "waiting")

    def test_join_approve_and_second_phone_rejected(self):
        session = service.start_session()
        url = reverse("archive:phone_join", args=[session.join_token])
        response = self.phone.post(url, HTTP_USER_AGENT=PHONE_AGENT)
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, CaptureSession.Status.JOIN_REQUESTED)
        self.assertEqual(session.phone_user_agent, PHONE_AGENT)
        self.assertEqual(session.phone_token, response.json()["phone_token"])
        self.assertEqual(Client().post(url).status_code, 409)

        approve = reverse("archive:capture_session_approve", args=[session.pk])
        self.assertEqual(self.laptop.post(approve).status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.status, CaptureSession.Status.CONNECTED)
        self.assertEqual(self.laptop.post(approve).status_code, 409)

    def test_deny_is_final(self):
        session = service.start_session()
        token = service.join(session, "ua")
        deny = reverse("archive:capture_session_deny", args=[session.pk])
        self.assertEqual(self.laptop.post(deny).status_code, 200)
        response = self.phone_get("archive:phone_poll", token=token)
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()["state"], "denied")

    def test_phone_responses_are_never_cached(self):
        # Chrome caches a bare 410 forever, and every session shares the poll URL.
        session = service.start_session()
        page = self.phone.get(reverse("archive:phone_page", args=[session.join_token]))
        join = self.phone.post(reverse("archive:phone_join", args=[session.join_token]))
        token = join.json()["phone_token"]
        service.end(session)
        gone = self.phone_get("archive:phone_poll", token=token)
        self.assertEqual(gone.status_code, 410)
        for response in (page, join, gone):
            self.assertIn("no-store", response.headers["Cache-Control"])
        # A versioned script URL makes phones drop an older cached phone.js.
        self.assertRegex(page.content.decode(), r"archive/js/phone\.js\?v=\d+")

    def test_join_unknown_or_finished_token(self):
        url = reverse("archive:phone_join", args=["nope"])
        self.assertEqual(self.phone.post(url).status_code, 410)
        session = service.start_session()
        service.end(session)
        url = reverse("archive:phone_join", args=[session.join_token])
        self.assertEqual(self.phone.post(url).status_code, 410)

    def test_end_endpoint(self):
        self.connect()
        end = reverse("archive:capture_session_end", args=[self.session.pk])
        self.assertEqual(self.laptop.post(end).status_code, 200)
        self.assertEqual(self.laptop.post(end).status_code, 409)

    def test_state_without_session(self):
        data = self.laptop.get(reverse("archive:capture_session")).json()
        self.assertEqual(data, {"session": None, "capture": None})

    def test_join_url_only_while_waiting(self):
        session = service.start_session()
        data = self.laptop.get(reverse("archive:capture_session")).json()
        self.assertIn("join_url", data["session"])
        service.join(session, "ua")
        data = self.laptop.get(reverse("archive:capture_session")).json()
        self.assertNotIn("join_url", data["session"])


class PhoneTokenTests(CaptureTestCase):
    def test_token_enforced(self):
        self.connect()
        for name, method, args in (
            ("archive:phone_poll", "get", ()),
            ("archive:phone_status", "post", ()),
            ("archive:phone_capture_start", "post", (Capture().pk,)),
            ("archive:phone_capture_upload", "post", (Capture().pk,)),
            ("archive:phone_capture_error", "post", (Capture().pk,)),
        ):
            url = reverse(name, args=args)
            for headers in ({}, {"HTTP_X_PHONE_TOKEN": "wrong"}):
                response = getattr(Client(), method)(url, **headers)
                self.assertEqual(response.status_code, 403, (name, headers))

    def test_join_token_is_not_a_phone_token(self):
        self.connect()
        response = self.phone_get("archive:phone_poll", token=self.session.join_token)
        self.assertEqual(response.status_code, 403)

    def test_poll_reports_state_and_requested_capture(self):
        self.connect()
        data = self.phone_get("archive:phone_poll").json()
        self.assertEqual(
            data,
            {
                "state": "connected",
                "capture_id": None,
                "camera_lock": {"locked": False, "request": 0},
            },
        )
        capture = service.request_capture(self.item)
        data = self.phone_get("archive:phone_poll").json()
        self.assertEqual(data["capture_id"], str(capture.pk))
        self.phone_post("archive:phone_capture_start", capture.pk)
        self.assertIsNone(self.phone_get("archive:phone_poll").json()["capture_id"])

    def test_status_report(self):
        self.connect()
        body = {"camera_info": {"label": "Back camera"}, "camera_error": ""}
        response = self.phone_post(
            "archive:phone_status",
            data=json.dumps(body),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.session.refresh_from_db()
        self.assertEqual(self.session.camera_info, {"label": "Back camera"})
        self.phone_post(
            "archive:phone_status",
            data=json.dumps({"camera_error": "Blocked"}),
            content_type="application/json",
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.camera_error, "Blocked")
        bad = self.phone_post(
            "archive:phone_status", data="[1]", content_type="application/json"
        )
        self.assertEqual(bad.status_code, 400)
        bad_lock = self.phone_post(
            "archive:phone_status",
            data=json.dumps({"camera_lock": "locked"}),
            content_type="application/json",
        )
        self.assertEqual(bad_lock.status_code, 400)


class CameraLockTests(CaptureTestCase):
    def lock(self, locked="true"):
        return self.laptop.post(
            reverse("archive:capture_session_lock", args=[self.session.pk]),
            {"locked": locked},
        )

    def test_lock_request_reaches_phone_and_report_reaches_laptop(self):
        self.connect()
        response = self.lock()
        self.assertEqual(response.status_code, 200)
        session = response.json()["session"]
        self.assertTrue(session["camera_lock"])
        self.assertEqual(session["camera_lock_request"], 1)
        poll = self.phone_get("archive:phone_poll").json()
        self.assertEqual(poll["camera_lock"], {"locked": True, "request": 1})

        report = {"request": 1, "state": "locked", "held": ["exposure"]}
        self.phone_post(
            "archive:phone_status",
            data=json.dumps({"camera_lock": report}),
            content_type="application/json",
        )
        state = self.laptop.get(reverse("archive:capture_session")).json()
        self.assertEqual(state["session"]["camera_lock_status"], report)

    def test_lock_report_keeps_camera_error_and_info(self):
        self.connect()
        service.update_camera(self.session, info={"label": "Back"}, error="Blocked")
        self.phone_post(
            "archive:phone_status",
            data=json.dumps({"camera_lock": {"request": 0, "state": "auto"}}),
            content_type="application/json",
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.camera_error, "Blocked")
        self.assertEqual(self.session.camera_info, {"label": "Back"})

    def test_lock_again_and_unlock_bump_the_request(self):
        self.connect()
        self.lock()
        self.lock()
        session = self.lock("false").json()["session"]
        self.assertFalse(session["camera_lock"])
        self.assertEqual(session["camera_lock_request"], 3)

    def test_lock_needs_connected_phone_and_valid_choice(self):
        self.connect()
        self.assertEqual(self.lock("maybe").status_code, 400)
        service.end(self.session)
        self.assertEqual(self.lock().status_code, 409)
        self.session.refresh_from_db()
        self.assertEqual(self.session.camera_lock_request, 0)


class TestPhotoTests(CaptureTestCase):
    def take_test(self, data=b"\xff\xd8test"):
        response = self.laptop.post(reverse("archive:capture_test"))
        self.assertEqual(response.status_code, 201)
        capture = Capture.objects.get(pk=response.json()["capture"]["id"])
        self.phone_post("archive:phone_capture_start", capture.pk)
        self.assertEqual(self.phone_upload(capture, data=data).status_code, 200)
        capture.refresh_from_db()
        return capture

    def test_test_photo_shown_on_connect_page_only(self):
        self.connect()
        capture = self.take_test(data=b"detail")
        self.assertIsNone(capture.item)
        state = self.laptop.get(reverse("archive:capture_session")).json()
        self.assertEqual(state["capture"]["id"], str(capture.pk))
        self.assertTrue(state["capture"]["test"])
        file = self.laptop.get(state["capture"]["file_url"])
        self.assertEqual(b"".join(file.streaming_content), b"detail")
        item_state = self.laptop.get(
            reverse("archive:capture_session"), {"item": self.item.pk}
        ).json()
        self.assertIsNone(item_state["capture"])
        attention = self.laptop.get(reverse("archive:attention"))
        self.assertNotContains(attention, str(capture.pk))

    def test_test_photo_cannot_be_uploaded(self):
        self.connect()
        capture = self.take_test()
        response = self.laptop.post(
            reverse("archive:capture_accept", args=[capture.pk])
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Photo.objects.count(), 0)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.RECEIVED)

    def test_new_test_photo_replaces_the_last(self):
        self.connect()
        first = self.take_test()
        with self.captureOnCommitCallbacks(execute=True):
            self.laptop.post(reverse("archive:capture_test"))
        first.refresh_from_db()
        self.assertEqual(first.status, Capture.Status.DISCARDED)
        self.assertEqual(list((self.staging / "captures").iterdir()), [])

    def test_new_session_clears_test_photo(self):
        self.connect()
        capture = self.take_test()
        with self.captureOnCommitCallbacks(execute=True):
            service.start_session()
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.DISCARDED)
        self.assertEqual(list((self.staging / "captures").iterdir()), [])

    def test_test_photo_needs_connected_idle_phone(self):
        self.assertEqual(
            self.laptop.post(reverse("archive:capture_test")).status_code, 409
        )
        self.connect()
        service.request_capture(self.item)
        response = self.laptop.post(reverse("archive:capture_test"))
        self.assertEqual(response.status_code, 409)

    def test_test_photo_does_not_block_item_photos(self):
        self.connect()
        self.take_test()
        self.assertEqual(self.take().status, Capture.Status.RECEIVED)

    def test_test_photo_ignores_remembered_rotation(self):
        self.connect()
        capture = self.take(data=jpeg_bytes())
        service.rotate(capture)
        service.discard(capture)
        test = self.take_test(data=jpeg_bytes())
        self.assertEqual(test.rotation, 0)
        self.assertEqual((test.width, test.height), (4000, 3000))


class TimeoutTests(CaptureTestCase):
    def test_waiting_session_expires(self):
        session = service.start_session()
        with self.in_future(minutes=14):
            self.assertEqual(
                service.refresh_session(session).status, CaptureSession.Status.WAITING
            )
        with self.in_future(minutes=16):
            self.assertEqual(
                service.refresh_session(session).status, CaptureSession.Status.ENDED
            )

    def test_silent_phone_disconnects_and_stays_disconnected(self):
        token = self.connect()
        with self.in_future(seconds=14):
            self.assertEqual(
                service.refresh_session(self.session).status,
                CaptureSession.Status.CONNECTED,
            )
        with self.in_future(seconds=16):
            self.assertEqual(
                service.refresh_session(self.session).status,
                CaptureSession.Status.DISCONNECTED,
            )
        response = self.phone_get("archive:phone_poll", token=token)
        self.assertEqual(response.status_code, 410)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, CaptureSession.Status.DISCONNECTED)
        self.assertFalse(service.approve(self.session))

    def test_polling_keeps_phone_connected(self):
        self.connect()
        with self.in_future(seconds=10):
            self.assertEqual(self.phone_get("archive:phone_poll").status_code, 200)
        with self.in_future(seconds=20):
            self.assertEqual(self.phone_get("archive:phone_poll").status_code, 200)

    def test_requested_capture_times_out(self):
        self.connect()
        capture = service.request_capture(self.item)
        with self.in_future(seconds=29):
            service.touch(self.session)
            service.refresh_session(self.session)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.REQUESTED)
        with self.in_future(seconds=31):
            service.touch(self.session)
            service.refresh_session(self.session)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.FAILED)
        self.assertIn("did not respond", capture.error)

    def test_taking_capture_times_out_later(self):
        self.connect()
        capture = service.request_capture(self.item)
        service.start_taking(capture)
        with self.in_future(seconds=100):
            service.touch(self.session)
            service.refresh_session(self.session)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.TAKING)
        with self.in_future(seconds=181):
            service.touch(self.session)
            service.refresh_session(self.session)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.FAILED)

    def test_late_upload_of_failed_capture_rejected(self):
        self.connect()
        capture = service.request_capture(self.item)
        self.phone_post("archive:phone_capture_start", capture.pk)
        service.fail(capture, "timed out")
        self.assertEqual(self.phone_upload(capture).status_code, 409)
        self.assertEqual(self.staged_names(), [])

    def test_ending_session_fails_outstanding_capture(self):
        self.connect()
        capture = service.request_capture(self.item)
        service.end(self.session)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.FAILED)


class TakePhotoTests(CaptureTestCase):
    def url(self, item=None):
        return reverse("archive:capture_create", args=[(item or self.item).pk])

    def test_requires_connected_session(self):
        self.assertEqual(self.laptop.post(self.url()).status_code, 409)
        service.start_session()
        self.assertEqual(self.laptop.post(self.url()).status_code, 409)

    def test_creates_capture_then_conflicts_while_outstanding(self):
        self.connect()
        response = self.laptop.post(self.url())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["capture"]["status"], "requested")
        other = self.make_item(title="Other")
        again = self.laptop.post(self.url(other))
        self.assertEqual(again.status_code, 409)
        self.assertIn("already", again.json()["error"])

    def test_conflicts_while_item_has_unreviewed_capture(self):
        self.connect()
        self.take()
        response = self.laptop.post(self.url())
        self.assertEqual(response.status_code, 409)
        self.assertIn("waiting for review", response.json()["error"])

    def test_other_item_allowed_while_one_awaits_review(self):
        self.connect()
        self.take()
        other = self.make_item(title="Other")
        self.assertEqual(self.laptop.post(self.url(other)).status_code, 201)

    def test_database_limits(self):
        self.connect()
        service.request_capture(self.item)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Capture.objects.create(session=self.session, item=self.item)

    def test_state_includes_capture_for_item(self):
        self.connect()
        capture = service.request_capture(self.item)
        url = reverse("archive:capture_session")
        data = self.laptop.get(url, {"item": self.item.pk}).json()
        self.assertEqual(data["capture"]["id"], str(capture.pk))
        other = self.make_item(title="Other")
        data = self.laptop.get(url, {"item": other.pk}).json()
        self.assertIsNone(data["capture"])

    def test_failed_capture_shown_until_next_request(self):
        self.connect()
        capture = service.request_capture(self.item)
        service.fail(capture, "Camera error")
        url = reverse("archive:capture_session")
        data = self.laptop.get(url, {"item": self.item.pk}).json()
        self.assertEqual(data["capture"]["error"], "Camera error")
        self.assertEqual(self.laptop.post(self.url()).status_code, 201)


class PhoneUploadTests(CaptureTestCase):
    def test_upload_stores_file_and_marks_received(self):
        self.connect()
        capture = service.request_capture(self.item)
        self.assertEqual(
            self.phone_post("archive:phone_capture_start", capture.pk).status_code, 200
        )
        response = self.phone_upload(capture, data=b"IMG", width=100, height=50)
        self.assertEqual(response.status_code, 200)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.RECEIVED)
        self.assertEqual((capture.width, capture.height, capture.size), (100, 50, 3))
        self.assertEqual(capture.file.name, f"captures/{capture.pk}.jpg")
        self.assertEqual((self.staging / capture.file.name).read_bytes(), b"IMG")
        self.assertEqual(
            [p.name for p in (self.staging / "captures").iterdir()],
            [f"{capture.pk}.jpg"],
        )

    def test_upload_requires_taking_state(self):
        self.connect()
        capture = service.request_capture(self.item)
        self.assertEqual(self.phone_upload(capture).status_code, 409)

    def test_upload_is_idempotent(self):
        self.connect()
        capture = self.take(data=b"first")
        again = self.phone_upload(capture, data=b"second")
        self.assertEqual(again.status_code, 200)
        capture.refresh_from_db()
        self.assertEqual((self.staging / capture.file.name).read_bytes(), b"first")

    def test_rejects_non_image_and_bad_fields(self):
        self.connect()
        capture = service.request_capture(self.item)
        self.phone_post("archive:phone_capture_start", capture.pk)
        pdf = SimpleUploadedFile("a.pdf", b"x", content_type="application/pdf")
        response = self.phone_post(
            "archive:phone_capture_upload",
            capture.pk,
            data={"image": pdf, "width": 1, "height": 1, "method": "video_frame"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.phone_upload(capture, method="bogus").status_code, 400)
        self.assertEqual(self.phone_upload(capture, width="x").status_code, 400)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.TAKING)

    def test_cross_session_capture_rejected(self):
        self.connect()
        capture = service.request_capture(self.item)
        self.phone_post("archive:phone_capture_start", capture.pk)
        old_token = self.token
        self.connect()  # a new session replaces the first
        self.assertEqual(
            self.phone_post("archive:phone_capture_start", capture.pk).status_code, 404
        )
        self.assertEqual(self.phone_upload(capture).status_code, 404)
        stale = self.phone_get("archive:phone_poll", token=old_token)
        self.assertEqual(stale.status_code, 410)

    def test_error_marks_failed(self):
        self.connect()
        capture = service.request_capture(self.item)
        self.phone_post("archive:phone_capture_start", capture.pk)
        response = self.phone_post(
            "archive:phone_capture_error", capture.pk, data={"error": "Lens blocked"}
        )
        self.assertEqual(response.status_code, 200)
        capture.refresh_from_db()
        self.assertEqual((capture.status, capture.error), ("failed", "Lens blocked"))

    def test_start_requires_requested_state(self):
        self.connect()
        capture = self.take()
        response = self.phone_post("archive:phone_capture_start", capture.pk)
        self.assertEqual(response.status_code, 409)


class ReviewTests(CaptureTestCase):
    def accept(self, capture, **data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.laptop.post(
                reverse("archive:capture_accept", args=[capture.pk]), data
            )

    def test_capture_file_served_for_review(self):
        self.connect()
        capture = self.take(data=b"review-me")
        response = self.laptop.get(reverse("archive:capture_file", args=[capture.pk]))
        self.assertEqual(b"".join(response.streaming_content), b"review-me")
        self.assertEqual(response["Content-Type"], "image/jpeg")

    def test_accept_creates_ordered_photo_and_deletes_capture_file(self):
        self.connect()
        existing = self.stage()
        capture = self.take(data=b"accepted")
        response = self.accept(capture, title="Front")
        self.assertEqual(response.status_code, 200)
        photo = Photo.objects.get(pk=response.json()["photo"]["id"])
        self.assertEqual(photo.order, existing.order + 1)
        self.assertEqual(photo.title, "Front")
        self.assertEqual(photo.status, Photo.Status.PENDING)
        self.assertEqual(
            (self.staging / photo.staged_file.name).read_bytes(), b"accepted"
        )
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.ACCEPTED)
        self.assertEqual(capture.photo, photo)
        self.assertEqual(capture.file.name, "")
        self.assertEqual(list((self.staging / "captures").iterdir()), [])

    def test_accept_is_idempotent(self):
        self.connect()
        capture = self.take()
        first = self.accept(capture).json()["photo"]["id"]
        second = self.accept(capture).json()["photo"]["id"]
        self.assertEqual(first, second)
        self.assertEqual(Photo.objects.count(), 1)

    def test_deleting_accepted_photo_removes_its_capture(self):
        self.connect()
        capture = self.take()
        photo = self.accept(capture).json()["photo"]
        with self.captureOnCommitCallbacks(execute=True):
            response = self.laptop.post(photo["delete_url"])
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Capture.objects.filter(pk=capture.pk).exists())
        self.assertEqual(list(self.staging.glob("*.*")), [])
        next_capture = self.take()
        self.assertEqual(next_capture.status, Capture.Status.RECEIVED)

    def test_accepted_photo_uploads_through_existing_endpoint(self):
        self.connect()
        capture = self.take()
        photo_id = self.accept(capture).json()["photo"]["id"]
        with mock.patch("archive.photos.get_drive_client", return_value=self.client):
            response = self.laptop.post(
                reverse("archive:photo_upload", args=[photo_id])
            )
        self.assertEqual(response.json()["status"], "uploaded")

    def test_accept_failure_rolls_back(self):
        self.connect()
        capture = self.take()
        with mock.patch.object(Photo, "save", side_effect=RuntimeError("db")):
            with self.assertRaises(RuntimeError):
                service.accept(capture)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.RECEIVED)
        self.assertEqual(Photo.objects.count(), 0)
        self.assertTrue((self.staging / capture.file.name).exists())

    def test_discard(self):
        self.connect()
        capture = self.take()
        url = reverse("archive:capture_discard", args=[capture.pk])
        self.assertEqual(self.laptop.post(url).status_code, 200)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.DISCARDED)
        self.assertEqual(list((self.staging / "captures").iterdir()), [])
        self.assertEqual(Photo.objects.count(), 0)
        self.assertEqual(self.laptop.post(url).status_code, 409)

    def rotate(self, capture, direction="clockwise"):
        return self.laptop.post(
            reverse("archive:capture_rotate", args=[capture.pk]),
            {"direction": direction},
        )

    def test_rotate_before_accepting(self):
        self.connect()
        original = jpeg_bytes()
        capture = self.take(data=original)
        before = self.laptop.get(
            reverse("archive:capture_session"), {"item": self.item.pk}
        ).json()["capture"]
        response = self.rotate(capture)
        self.assertEqual(response.status_code, 200)
        data = response.json()["capture"]
        self.assertEqual((data["width"], data["height"]), (3000, 4000))
        self.assertNotEqual(data["file_url"], before["file_url"])
        self.assertEqual(
            self.laptop.get(data["file_url"])["Cache-Control"].count("no-store"), 1
        )
        self.assertEqual(self.rotate(capture, "anticlockwise").status_code, 200)
        self.assertEqual(self.rotate(capture, "anticlockwise").status_code, 200)

        photo_id = self.accept(capture).json()["photo"]["id"]
        photo = Photo.objects.get(pk=photo_id)
        staged = self.staging / photo.staged_file.name
        with Image.open(staged) as image:
            self.assertEqual(image.getexif()[0x0112], 8)
        content = staged.read_bytes()
        scan = original.index(b"\xff\xda")
        self.assertEqual(content[content.index(b"\xff\xda") :], original[scan:])

    def test_rotate_png_frame(self):
        self.connect()
        buffer = io.BytesIO()
        Image.new("RGB", (40, 20), "white").save(buffer, "PNG")
        capture = self.take(data=buffer.getvalue(), content_type="image/png")
        self.assertEqual(self.rotate(capture).status_code, 200)
        with Image.open(self.staging / capture.file.name) as image:
            self.assertEqual(image.size, (20, 40))

    def test_rotate_rejections_leave_capture_unchanged(self):
        self.connect()
        capture = self.take(data=b"\xff\xd8photo")
        response = self.rotate(capture)
        self.assertEqual(response.status_code, 409)
        self.assertIn("not a valid JPEG", response.json()["error"])
        self.assertEqual(self.rotate(capture, "sideways").status_code, 400)
        capture.refresh_from_db()
        self.assertEqual((capture.width, capture.height), (4000, 3000))
        self.assertEqual(
            (self.staging / capture.file.name).read_bytes(), b"\xff\xd8photo"
        )
        service.discard(capture)
        self.assertEqual(self.rotate(capture).status_code, 409)

    def test_next_photo_gets_the_previous_rotation(self):
        self.connect()
        first = self.take(data=jpeg_bytes())
        self.assertEqual(first.rotation, 0)
        self.rotate(first)
        self.rotate(first)
        self.rotate(first)
        first.refresh_from_db()
        self.assertEqual(first.rotation, 3)
        self.accept(first)

        second = self.take(data=jpeg_bytes())
        self.assertEqual(second.rotation, 3)
        self.assertEqual((second.width, second.height), (3000, 4000))
        with Image.open(self.staging / second.file.name) as image:
            self.assertEqual(image.getexif()[0x0112], 8)
        state = self.laptop.get(
            reverse("archive:capture_session"), {"item": self.item.pk}
        ).json()
        self.assertEqual(state["capture"]["rotation"], 3)
        self.assertEqual(
            state["capture"]["size"], (self.staging / second.file.name).stat().st_size
        )

        self.rotate(second)
        self.accept(second)
        third = self.take(data=jpeg_bytes())
        self.assertEqual(third.rotation, 0)
        with Image.open(self.staging / third.file.name) as image:
            self.assertNotIn(0x0112, image.getexif())

    def test_half_turn_is_remembered_after_discard(self):
        self.connect()
        first = self.take(data=jpeg_bytes())
        self.rotate(first)
        self.rotate(first)
        service.discard(first)
        second = self.take(data=jpeg_bytes())
        self.assertEqual(second.rotation, 2)
        self.assertEqual((second.width, second.height), (4000, 3000))
        with Image.open(self.staging / second.file.name) as image:
            self.assertEqual(image.getexif()[0x0112], 3)

    def test_unrotatable_photo_is_kept_as_sent(self):
        self.connect()
        first = self.take(data=jpeg_bytes())
        self.rotate(first)
        self.accept(first)
        second = self.take(data=b"\xff\xd8photo")
        self.assertEqual(second.rotation, 0)
        self.assertEqual((second.width, second.height), (4000, 3000))
        self.assertEqual(
            (self.staging / second.file.name).read_bytes(), b"\xff\xd8photo"
        )

    def test_retake_replaces_only_the_unconfirmed_capture(self):
        self.connect()
        kept = Photo.objects.create(item=self.item, status=Photo.Status.PENDING)
        capture = self.take()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.laptop.post(
                reverse("archive:capture_retake", args=[capture.pk])
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["capture"]["status"], "requested")
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.DISCARDED)
        self.assertEqual(list((self.staging / "captures").iterdir()), [])
        self.assertEqual(list(Photo.objects.all()), [kept])

    def test_retake_without_connection_keeps_capture(self):
        self.connect()
        capture = self.take()
        service.end(self.session)
        response = self.laptop.post(
            reverse("archive:capture_retake", args=[capture.pk])
        )
        self.assertEqual(response.status_code, 409)
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.RECEIVED)

    def test_unreviewed_capture_survives_session_end(self):
        self.connect()
        capture = self.take()
        service.end(self.session)
        with self.in_future(minutes=60):
            service.current_session()
        capture.refresh_from_db()
        self.assertEqual(capture.status, Capture.Status.RECEIVED)
        data = self.laptop.get(
            reverse("archive:capture_session"), {"item": self.item.pk}
        ).json()
        self.assertEqual(data["session"]["status"], "ended")
        self.assertEqual(data["capture"]["status"], "received")
        self.assertEqual(self.accept(capture).status_code, 200)


class QrAndJoinUrlTests(CaptureTestCase):
    def test_qr_svg_for_waiting_session(self):
        session = service.start_session()
        response = self.laptop.get(
            reverse("archive:capture_session_qr", args=[session.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", response.content)

    def test_qr_not_served_after_join(self):
        session = service.start_session()
        service.join(session, "ua")
        response = self.laptop.get(
            reverse("archive:capture_session_qr", args=[session.pk])
        )
        self.assertEqual(response.status_code, 404)

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_join_url_from_request_host(self):
        session = service.start_session()
        data = self.laptop.get(
            reverse("archive:capture_session"), HTTP_HOST="192.168.1.20:8000"
        ).json()["session"]
        self.assertEqual(
            data["join_url"], f"http://192.168.1.20:8000/phone/{session.join_token}/"
        )
        self.assertFalse(data["localhost_warning"])

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_localhost_warning(self):
        service.start_session()
        for host in ("localhost:8000", "127.0.0.1:8000", "[::1]:8000"):
            data = self.laptop.get(
                reverse("archive:capture_session"), HTTP_HOST=host
            ).json()["session"]
            self.assertTrue(data["localhost_warning"], host)

    @override_settings(HEIRLOOM_PHONE_BASE_URL="http://192.168.1.20:8000")
    def test_phone_base_url_overrides_request_host(self):
        session = service.start_session()
        data = self.laptop.get(reverse("archive:capture_session")).json()["session"]
        self.assertEqual(
            data["join_url"], f"http://192.168.1.20:8000/phone/{session.join_token}/"
        )
        self.assertFalse(data["localhost_warning"])


class PhonePageTests(CaptureTestCase):
    def test_page_without_navbar_or_archive_data(self):
        session = service.start_session()
        response = self.phone.get(
            reverse("archive:phone_page", args=[session.join_token])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "navbar")
        self.assertNotContains(response, self.item.title)
        self.assertContains(response, 'data-session-over="false"')

    def test_unknown_or_finished_token(self):
        response = self.phone.get(reverse("archive:phone_page", args=["nope"]))
        self.assertContains(response, 'data-session-over="true"')
        session = service.start_session()
        service.end(session)
        response = self.phone.get(
            reverse("archive:phone_page", args=[session.join_token])
        )
        self.assertContains(response, 'data-session-over="true"')

    def test_phone_responses_contain_no_item_data(self):
        self.connect()
        capture = service.request_capture(self.item)
        responses = [
            self.phone_get("archive:phone_poll"),
            self.phone_post("archive:phone_capture_start", capture.pk),
            self.phone_upload(capture),
        ]
        for response in responses:
            text = response.content.decode()
            self.assertNotIn(self.item.title, text)
            self.assertNotIn(str(self.item.pk), text.replace(str(capture.pk), ""))
        poll = self.phone_get("archive:phone_poll").json()
        self.assertEqual(set(poll), {"state", "capture_id", "camera_lock"})


class ItemPageCaptureTests(CaptureTestCase):
    def test_capture_panel_only_in_view_mode(self):
        view = self.laptop.get(self.item.get_absolute_url())
        self.assertContains(view, 'id="capture-panel"')
        self.assertContains(view, "capture.js")
        self.assertContains(view, 'id="cp-zoom"')
        self.assertNotContains(view, 'id="cp-test-take"')
        self.assertNotContains(view, 'id="cp-lock"')
        edit = self.laptop.get(reverse("archive:item_edit", args=[self.item.pk]))
        self.assertNotContains(edit, 'id="capture-panel"')
        new = self.laptop.get(reverse("archive:item_create"))
        self.assertNotContains(new, 'id="capture-panel"')


class ConnectPageTests(CaptureTestCase):
    def test_connect_page_without_item_and_navbar_link(self):
        response = self.laptop.get(reverse("archive:capture_connect"))
        self.assertContains(response, 'id="capture-panel"')
        self.assertContains(response, "capture.js")
        self.assertNotContains(response, "data-item=")
        self.assertNotContains(response, 'id="cp-take"')
        self.assertNotContains(response, 'id="cp-accept"')
        self.assertContains(response, 'id="cp-lock"')
        self.assertContains(response, 'id="cp-test-take"')
        self.assertContains(response, reverse("archive:capture_test"))
        self.assertContains(response, reverse("archive:capture_connect"))

    def test_navbar_link_on_other_pages(self):
        response = self.laptop.get(reverse("archive:home"))
        self.assertContains(response, reverse("archive:capture_connect"))

    def test_state_endpoint_works_without_item(self):
        self.connect()
        data = self.laptop.get(reverse("archive:capture_session")).json()
        self.assertEqual(data["session"]["status"], "connected")
        self.assertIsNone(data["capture"])
