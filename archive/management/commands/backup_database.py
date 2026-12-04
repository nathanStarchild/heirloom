import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from archive.drive import DriveNotConfigured, get_drive_client
from archive.photos import _describe_error

BACKUPS_FOLDER_NAME = "Backups"
FOLDER_PROPERTIES = {"heirloom_role": "db_backups"}
FILE_PROPERTIES = {"heirloom_role": "db_backup"}


class BackupVerificationError(Exception):
    """Drive's copy of the backup does not match the local file."""


def write_local_copy(destination):
    """Write a consistent copy of the database using SQLite's backup API."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    connection.ensure_connection()
    target = sqlite3.connect(destination)
    try:
        connection.connection.backup(target)
    except BaseException:
        target.close()
        destination.unlink(missing_ok=True)
        raise
    target.close()


def _md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backups_folder(client, root_id):
    found = client.find_files(root_id, FOLDER_PROPERTIES)
    if found:
        return found[0]["id"]
    folder_id = client.generate_id()
    client.create_folder(folder_id, BACKUPS_FOLDER_NAME, root_id, FOLDER_PROPERTIES)
    return folder_id


def upload_backup(path, client=None):
    """Upload the file to the Drive Backups folder, verify it, return its ID."""
    root_id = settings.GOOGLE_DRIVE["folder_id"]
    if not root_id:
        raise DriveNotConfigured(
            "Google Drive is not configured: GOOGLE_DRIVE_FOLDER_ID is not set."
        )
    client = client or get_drive_client()
    folder_id = _backups_folder(client, root_id)
    file_id = client.generate_id()
    remote = client.upload_file(
        file_id,
        path.name,
        folder_id,
        str(path),
        "application/vnd.sqlite3",
        FILE_PROPERTIES,
    )
    if (
        remote.get("md5Checksum") != _md5(path)
        or int(remote.get("size", -1)) != path.stat().st_size
    ):
        raise BackupVerificationError(
            "Google Drive's copy does not match the local backup."
        )
    return file_id


class Command(BaseCommand):
    help = (
        "Write a consistent copy of the database and upload it to the Backups "
        "folder in Google Drive. Backups in Drive are never deleted."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--local-only",
            action="store_true",
            help="Only write the local copy; do not use Google Drive.",
        )

    def handle(self, *args, **options):
        name = f"heirloom-db-{datetime.now():%Y%m%d-%H%M%S}.sqlite3"
        path = Path(settings.HEIRLOOM_STAGING_DIR) / "backups" / name
        try:
            write_local_copy(path)
        except (sqlite3.Error, OSError) as error:
            raise CommandError(f"Could not copy the database: {error}")
        if options["local_only"]:
            self.stdout.write(f"Local backup written to {path}")
            return
        try:
            file_id = upload_backup(path)
        except Exception as error:
            reason = (
                str(error)
                if isinstance(error, BackupVerificationError)
                else _describe_error(error)
            )
            raise CommandError(
                f"The backup was not uploaded to Google Drive: {reason} "
                f"The local copy is kept at {path}"
            )
        path.unlink(missing_ok=True)
        self.stdout.write(
            f"Backup uploaded as {name}: "
            f"https://drive.google.com/file/d/{file_id}/view"
        )
