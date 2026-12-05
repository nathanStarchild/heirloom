from django.urls import path

from . import capture_views, views

app_name = "archive"

urlpatterns = [
    path("", views.home, name="home"),
    path("attention/", views.attention, name="attention"),
    path("items/new/", views.item_create, name="item_create"),
    path("items/<int:pk>/", views.item_detail, name="item_detail"),
    path("items/<int:pk>/edit/", views.item_edit, name="item_edit"),
    path("items/<int:pk>/photos/", views.photo_stage, name="photo_stage"),
    path("photos/<int:pk>/upload/", views.photo_upload, name="photo_upload"),
    path("photos/<int:pk>/delete/", views.photo_delete, name="photo_delete"),
    path("photos/<int:pk>/file/", views.photo_file, name="photo_file"),
    path("capture/", views.capture_connect, name="capture_connect"),
    path(
        "capture/session/start/",
        capture_views.session_start,
        name="capture_session_start",
    ),
    path("capture/session/", capture_views.session_state, name="capture_session"),
    path(
        "capture/session/<int:pk>/approve/",
        capture_views.session_approve,
        name="capture_session_approve",
    ),
    path(
        "capture/session/<int:pk>/deny/",
        capture_views.session_deny,
        name="capture_session_deny",
    ),
    path(
        "capture/session/<int:pk>/end/",
        capture_views.session_end,
        name="capture_session_end",
    ),
    path(
        "capture/session/<int:pk>/lock/",
        capture_views.session_lock,
        name="capture_session_lock",
    ),
    path("capture/test/", capture_views.capture_test, name="capture_test"),
    path(
        "capture/session/<int:pk>/qr.svg",
        capture_views.session_qr,
        name="capture_session_qr",
    ),
    path(
        "items/<int:pk>/captures/", capture_views.capture_create, name="capture_create"
    ),
    path("captures/<uuid:pk>/file/", capture_views.capture_file, name="capture_file"),
    path(
        "captures/<uuid:pk>/accept/",
        capture_views.capture_accept,
        name="capture_accept",
    ),
    path(
        "captures/<uuid:pk>/retake/",
        capture_views.capture_retake,
        name="capture_retake",
    ),
    path(
        "captures/<uuid:pk>/rotate/",
        capture_views.capture_rotate,
        name="capture_rotate",
    ),
    path(
        "captures/<uuid:pk>/discard/",
        capture_views.capture_discard,
        name="capture_discard",
    ),
    path("phone/poll/", capture_views.phone_poll, name="phone_poll"),
    path("phone/status/", capture_views.phone_status, name="phone_status"),
    path(
        "phone/captures/<uuid:pk>/start/",
        capture_views.phone_capture_start,
        name="phone_capture_start",
    ),
    path(
        "phone/captures/<uuid:pk>/upload/",
        capture_views.phone_capture_upload,
        name="phone_capture_upload",
    ),
    path(
        "phone/captures/<uuid:pk>/error/",
        capture_views.phone_capture_error,
        name="phone_capture_error",
    ),
    path("phone/<str:join_token>/join/", capture_views.phone_join, name="phone_join"),
    path("phone/<str:join_token>/", capture_views.phone_page, name="phone_page"),
    path("people/", views.person_list, name="person_list"),
    path("people/<int:pk>/", views.person_detail, name="person_detail"),
    path("people/<int:pk>/aliases/new/", views.alias_add, name="alias_add"),
    path("aliases/<int:pk>/edit/", views.alias_update, name="alias_update"),
    path("aliases/<int:pk>/delete/", views.alias_delete, name="alias_delete"),
    path("api/people/", views.person_search, name="person_search"),
    path("api/people/new/", views.person_create, name="person_create"),
    path("api/languages/", views.language_search, name="language_search"),
    path("api/languages/new/", views.language_create, name="language_create"),
    path("api/locations/", views.location_search, name="location_search"),
    path("api/locations/new/", views.location_create, name="location_create"),
    path(
        "api/document-types/",
        views.document_type_search,
        name="document_type_search",
    ),
    path(
        "api/document-types/new/",
        views.document_type_create,
        name="document_type_create",
    ),
]
