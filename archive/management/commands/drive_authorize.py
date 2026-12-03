from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from google_auth_oauthlib.flow import InstalledAppFlow

from archive.drive import DRIVE_FILE_SCOPE, TOKEN_URI, DriveClient

AUTH_URI = "https://accounts.google.com/o/oauth2/auth"


class Command(BaseCommand):
    help = (
        "Sign in to Google once and print the refresh token and archive folder ID "
        "to store as environment variables."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--folder-id",
            help="Use this existing archive folder instead of creating one.",
        )
        parser.add_argument(
            "--folder-name",
            default="Heirloom archive",
            help="Name for the new folder (default: %(default)s).",
        )
        parser.add_argument(
            "--no-browser",
            action="store_true",
            help="Print the sign-in URL instead of opening a browser. Open it on "
            "this laptop; the redirect returns to a local port.",
        )

    def handle(self, *args, **options):
        config = settings.GOOGLE_DRIVE
        if not (config["client_id"] and config["client_secret"]):
            raise CommandError(
                "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET first."
            )
        flow = InstalledAppFlow.from_client_config(
            {
                "installed": {
                    "client_id": config["client_id"],
                    "client_secret": config["client_secret"],
                    "auth_uri": AUTH_URI,
                    "token_uri": TOKEN_URI,
                }
            },
            scopes=[DRIVE_FILE_SCOPE],
        )
        flow.run_local_server(
            port=0,
            access_type="offline",
            prompt="consent",
            open_browser=not options["no_browser"],
        )
        refresh_token = flow.credentials.refresh_token
        if not refresh_token:
            raise CommandError(
                "Google did not return a refresh token. Remove Heirloom at "
                "https://myaccount.google.com/permissions and run this again."
            )

        client = DriveClient(
            config["client_id"], config["client_secret"], refresh_token
        )
        folder_id = options["folder_id"]
        if folder_id:
            folder = client.get_file(folder_id)
        else:
            folder = client.create_folder(
                client.generate_id(), options["folder_name"], "root"
            )
            folder_id = folder["id"] if folder else None
        if (
            not folder
            or folder.get("trashed")
            or folder.get("mimeType") != "application/vnd.google-apps.folder"
        ):
            raise CommandError(
                f"Folder {folder_id} is not reachable with the new credentials. "
                "With the drive.file scope the app can only see folders it created."
            )

        self.stdout.write(
            self.style.SUCCESS(f"Authorized. Folder: {folder.get('name', folder_id)}")
        )
        self.stdout.write(
            self.style.WARNING(
                "The refresh token is a password-equivalent secret. Keep it out of "
                "source control."
            )
        )
        self.stdout.write(f"export GOOGLE_DRIVE_REFRESH_TOKEN={refresh_token}")
        self.stdout.write(f"export GOOGLE_DRIVE_FOLDER_ID={folder_id}")
