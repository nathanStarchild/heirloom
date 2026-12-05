"""Thin wrapper around the Google Drive API.

This is the only module that imports Google libraries, so tests can substitute
an in-memory fake. The app must never call Drive delete, empty-trash, or
permission-changing endpoints. The one exception to "never remove" is
trash_file, used when the operator deletes a photo: it moves that single file
to Drive's trash, where it can be restored for 30 days.
"""

from django.conf import settings
from google.auth.exceptions import RefreshError, TransportError  # noqa: F401
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
TOKEN_URI = "https://oauth2.googleapis.com/token"
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"
FILE_FIELDS = "id,name,mimeType,md5Checksum,size,trashed,parents"
UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024


def _quote(value):
    """Quote a value for a Drive query string."""
    escaped = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


class DriveNotConfigured(Exception):
    """Raised when the Google settings needed for Drive access are missing."""


def _is_http_status(error, status):
    return getattr(error.resp, "status", None) == status


class DriveClient:
    """One Drive service. Service objects are not thread-safe: create a new
    client per operation or request rather than sharing one."""

    def __init__(self, client_id, client_secret, refresh_token):
        self.credentials = Credentials(
            token=None,
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
            token_uri=TOKEN_URI,
            scopes=[DRIVE_FILE_SCOPE],
        )
        self.service = build(
            "drive", "v3", credentials=self.credentials, cache_discovery=False
        )

    def generate_id(self):
        response = (
            self.service.files()
            .generateIds(count=1, space="drive", type="files")
            .execute()
        )
        return response["ids"][0]

    def get_file(self, file_id):
        """Return the file's metadata, or None if it does not exist."""
        try:
            return (
                self.service.files().get(fileId=file_id, fields=FILE_FIELDS).execute()
            )
        except HttpError as error:
            if _is_http_status(error, 404):
                return None
            raise

    def create_folder(self, file_id, name, parent_id, app_properties=None):
        body = {
            "id": file_id,
            "name": name,
            "mimeType": FOLDER_MIME_TYPE,
            "parents": [parent_id],
        }
        if app_properties:
            body["appProperties"] = app_properties
        try:
            return self.service.files().create(body=body, fields=FILE_FIELDS).execute()
        except HttpError as error:
            if _is_http_status(error, 409):
                return self.get_file(file_id)
            raise

    def find_files(self, parent_id, app_properties):
        """Return files in the folder carrying all the given appProperties.

        With the drive.file scope this only sees files the app created.
        """
        clauses = [f"{_quote(parent_id)} in parents", "trashed = false"]
        clauses += [
            f"appProperties has {{ key={_quote(key)} and value={_quote(value)} }}"
            for key, value in app_properties.items()
        ]
        files, page_token = [], None
        while True:
            response = (
                self.service.files()
                .list(
                    q=" and ".join(clauses),
                    fields="nextPageToken,files(id,name,md5Checksum,size)",
                    pageToken=page_token,
                )
                .execute()
            )
            files += response.get("files", [])
            page_token = response.get("nextPageToken")
            if not page_token:
                return files

    def upload_file(self, file_id, name, parent_id, path, mimetype, app_properties):
        """Upload a local file under a pre-generated ID; return id, md5 and size."""
        body = {
            "id": file_id,
            "name": name,
            "parents": [parent_id],
            "appProperties": app_properties,
        }
        media = MediaFileUpload(
            path, mimetype=mimetype, resumable=True, chunksize=UPLOAD_CHUNK_SIZE
        )
        request = self.service.files().create(
            body=body, media_body=media, fields="id,md5Checksum,size"
        )
        try:
            response = None
            while response is None:
                _status, response = request.next_chunk()
            return response
        except HttpError as error:
            if _is_http_status(error, 409):
                return self.get_file(file_id)
            raise
        finally:
            # Release the file handle so the staged copy can be removed.
            fd = getattr(media, "_fd", None)
            if fd is not None:
                fd.close()

    def trash_file(self, file_id):
        """Move a file to Drive's trash. A file that does not exist is ignored."""
        try:
            self.service.files().update(
                fileId=file_id, body={"trashed": True}, fields="id,trashed"
            ).execute()
        except HttpError as error:
            if _is_http_status(error, 404):
                return
            raise

    def open_media(self, file_id):
        """Return a streaming requests response for the file's content.

        The caller must close it.
        """
        session = AuthorizedSession(self.credentials)
        response = session.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            params={"alt": "media"},
            stream=True,
        )
        response.raise_for_status()
        return response


def get_drive_client():
    """Return a new DriveClient, or raise DriveNotConfigured."""
    config = settings.GOOGLE_DRIVE
    if not (
        config["client_id"] and config["client_secret"] and config["refresh_token"]
    ):
        raise DriveNotConfigured(
            "Google Drive is not configured. Set GOOGLE_OAUTH_CLIENT_ID, "
            "GOOGLE_OAUTH_CLIENT_SECRET, GOOGLE_DRIVE_REFRESH_TOKEN and "
            "GOOGLE_DRIVE_FOLDER_ID (see README, run drive_authorize)."
        )
    return DriveClient(
        config["client_id"], config["client_secret"], config["refresh_token"]
    )
