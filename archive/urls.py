from django.urls import path

from . import views

app_name = "archive"

urlpatterns = [
    path("", views.home, name="home"),
    path("items/new/", views.item_create, name="item_create"),
    path("items/<int:pk>/", views.item_detail, name="item_detail"),
    path("items/<int:pk>/edit/", views.item_edit, name="item_edit"),
    path("items/<int:pk>/photos/", views.photo_stage, name="photo_stage"),
    path("photos/<int:pk>/upload/", views.photo_upload, name="photo_upload"),
    path("photos/<int:pk>/file/", views.photo_file, name="photo_file"),
    path("people/", views.person_list, name="person_list"),
    path("people/<int:pk>/", views.person_detail, name="person_detail"),
    path("people/<int:pk>/aliases/new/", views.alias_add, name="alias_add"),
    path("aliases/<int:pk>/edit/", views.alias_update, name="alias_update"),
    path("aliases/<int:pk>/delete/", views.alias_delete, name="alias_delete"),
    path("api/people/", views.person_search, name="person_search"),
    path("api/people/new/", views.person_create, name="person_create"),
    path("api/languages/", views.language_search, name="language_search"),
    path("api/languages/new/", views.language_create, name="language_create"),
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
