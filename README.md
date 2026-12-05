# Heirloom

A locally operated Django application for cataloguing family documents.

Household members: start with the [operator guide](docs/operator-guide.md).

## Development setup

The project targets Python 3.10 or later. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
pre-commit install
```

Run the formatter against all tracked files with:

```bash
pre-commit run --all-files
```

Apply database migrations and start the local development server with:

```bash
python manage.py migrate
python manage.py runserver
```

The project uses SQLite (`db.sqlite3` by default), which is created locally and
ignored by Git. Photos awaiting upload are staged under `staging/`, also ignored.

Run `python manage.py migrate` again whenever you pull changes that add
migrations, and once for any new, empty database. `runserver` warns about
unapplied migrations but does not apply them.

## Verification

With `DJANGO_SECRET_KEY` set (any value works for tests), run:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test archive
pre-commit run --all-files
```

To confirm migrations apply cleanly, run `python manage.py migrate` against a
fresh checkout with no `db.sqlite3` (the test runner also builds a fresh
database on every run).

## Data model notes

- Items have a primary `person` and/or `associated_people`; at least one is
  required. Create or change an Item's people with
  `item.save_with_people(associated_people)` (validates and saves atomically) or
  `item.replace_associated_people(people)`. Avoid `associated_people.set()`,
  which removes before adding and can be rejected.
- `date_*` and `associated_date_*` bounds are derived in `Item.save()`.
  `QuerySet.update()`/`bulk_update()` on those fields are rejected; save each
  Item instead.
- People, document types and items with photos are protected from deletion.

## Photos and Drive uploads

Photos are added from the Item page (`POST /items/<pk>/photos/`, one or more
`image/*` files). Each is streamed to the staging directory with its MD5 and
saved as a `pending` Photo; staging never contacts Google. The Item page then
uploads pending photos one at a time (`POST /photos/<pk>/upload/`) and shows
pending, uploading, uploaded or failed (with the error and a **Retry** button).

- Each Item gets its own subfolder in the archive root, created on its first
  upload. Files and folders are referenced by Drive ID, so renaming or moving
  them in Drive is safe.
- A photo is marked `uploaded` only after Drive confirms the checksum and size.
  Only then is the staged copy deleted; the app then streams it from Drive
  (`GET /photos/<pk>/file/`).
- Retries are safe: each photo has a pre-generated Drive file ID, so a lost
  response never creates a second copy.
- After an outage or crash, run `python manage.py upload_pending` to upload every
  pending, failed and stale (over 15 minutes) uploading photo.
- The app never permanently deletes or re-shares anything in Drive. The only
  exception to keeping files is **Delete** on a photo: its Drive copy moves to
  Drive's trash, where it can be restored for 30 days.

The Python code in `archive/photos.py` (`stage_photo`, `upload_photo`) is the
shared service; `archive/drive.py` is the only module that imports Google
libraries. Tests use an in-memory fake and a temporary staging directory.

## Phone capture sessions

The laptop operator can photograph an Item with a phone camera. The phone shows
a viewfinder only; it never receives Item details.

1. Choose **Connect phone** in the navbar (or in an Item's photo section) and scan the QR code on the phone. Do this once at the start; the session is not tied to an Item.
2. Choose **Allow** on the laptop when the phone asks to join.
3. Choose **Take photo**. The phone takes a full-resolution photo and sends it
   to the laptop, which shows it for review with its pixel size, file size and
   capture method. **Upload** adds it as the Item's next photo and uploads it to
   Drive; **Retake** replaces it; **Discard** drops it. Click the photo to see
   it at full size. Any rotation you apply is applied to the next photo too.

The **Connect phone** page can also lock the phone's exposure and white balance
(**Lock brightness and colour**), so pages do not come out lighter or darker
from shot to shot, and take a full-size **test photo** that is never uploaded.
Locking depends on the phone's Chrome supporting manual exposure or white
balance; the page shows what was locked.

Only one session is active at a time and it is not tied to an Item. A session
that is denied, disconnected (no contact for 15 seconds) or ended is never
reconnected; start a new one. An unreviewed capture is kept even if the session
ends. The phone and laptop talk by one-second HTTP polling, so there is no
WebSocket or extra server.

### Running the app for the phone

The phone must reach the laptop over the LAN, so open the app on the laptop at
its LAN address rather than `localhost`; the QR code is built from that address.

```bash
hostname -I   # the laptop's LAN IP, e.g. 192.168.1.20
export DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.20
python manage.py runserver 0.0.0.0:8000
```

Then browse to `http://192.168.1.20:8000` on the laptop. If the app is opened
on `localhost` the page warns beside the QR code; either use the LAN address or
set `HEIRLOOM_PHONE_BASE_URL=http://192.168.1.20:8000`. If `ufw` is active,
allow the port with `sudo ufw allow 8000/tcp`. The phone and laptop must be on
the same Wi-Fi network, not a guest network with client isolation. A DHCP
reservation on the router keeps the laptop's address stable.

### Starting the app from a script

`scripts/heirloom-start.sh` is the normal way to run the app on the LAN. It
runs from any directory, activates `.venv`, forces `DJANGO_DEBUG=false` (debug
pages would show settings and data to every device on the network), prints the
laptop's addresses (warning about any missing from `DJANGO_ALLOWED_HOSTS`), saves
a local database copy and migrates if migrations are pending, and runs
`python manage.py runserver --insecure 0.0.0.0:8000`. `--insecure` makes the
development server serve static files with debug off, which is acceptable on a
trusted LAN. When the server stops (including Ctrl+C) it runs `upload_pending`
and then `backup_database`, and prints whether each succeeded.

The script reads the app's settings from the environment, so add them to the end
of `.venv/bin/activate`. That file is Git-ignored, so the secrets stay out of the
repository. Use placeholder values like these and fill in your own:

```bash
export DJANGO_SECRET_KEY="replace-with-a-long-random-value"
export DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,192.168.1.20"
export GOOGLE_OAUTH_CLIENT_ID="replace-me"
export GOOGLE_OAUTH_CLIENT_SECRET="replace-me"
export GOOGLE_DRIVE_REFRESH_TOKEN="replace-me"
export GOOGLE_DRIVE_FOLDER_ID="replace-me"
# Optional: HEIRLOOM_PHONE_BASE_URL, HEIRLOOM_STAGING_DIR, HEIRLOOM_DATABASE_PATH
```

Recreating the virtual environment replaces `activate`, so these lines must be
added again; keep a private copy somewhere safe. Optionally add matching
`unset` lines inside the `deactivate` function. Do not add a separate env file.

### Database backups

`python manage.py backup_database` writes a consistent copy of the database
(SQLite's backup API, safe while the app runs) to
`backups/heirloom-db-YYYYMMDD-HHMMSS.sqlite3` under `HEIRLOOM_STAGING_DIR`,
uploads it to a `Backups` folder inside `GOOGLE_DRIVE_FOLDER_ID` (created on
first use), verifies the checksum and size, then deletes the local copy and
prints the Drive link. On failure it keeps the local copy, prints its path and
exits non-zero. Backups in Drive are never deleted or pruned. Use `--local-only`
to write just the local copy, for example without Drive configured.

### Phone setup (Chrome flag)

Chrome only allows camera access on secure origins, and the LAN address is plain
HTTP. Tell Chrome to treat it as secure once per phone:

1. On the phone, open Chrome and go to
   `chrome://flags/#unsafely-treat-insecure-origin-as-secure`.
2. Enter the origin, for example `http://192.168.1.20:8000`. Several origins may
   be entered separated by commas, so the home and the sister's-house addresses
   can both be listed.
3. Set the flag to **Enabled** and tap **Relaunch**.
4. Repeat when the laptop's address changes.

If the phone page shows the "treat as secure" message, the origin it displays is
exactly what to enter in the flag.

### Fallback, not implemented or tested

If the flag is not acceptable, a local certificate would give real HTTPS:

- install `mkcert` and `libnss3-tools`, run `mkcert -install`, then run
  `mkcert <laptop-ip> localhost 127.0.0.1`;
- run Caddy with a Caddyfile like
  `https://<laptop-ip>:8443 { tls <cert>.pem <key>.pem; reverse_proxy 127.0.0.1:8000 }`;
- copy `$(mkcert -CAROOT)/rootCA.pem` to each phone and install it under
  **Settings → Security & privacy → More security settings → Encryption &
  credentials → Install a certificate → CA certificate**;
- Django would also need `CSRF_TRUSTED_ORIGINS`, `SECURE_PROXY_SSL_HEADER`, and
  `HEIRLOOM_PHONE_BASE_URL` with `https`.

### Implementation notes

`archive/capture.py` holds the state transitions (conditional updates, as with
photo uploads) and `refresh_session`, which applies timeouts on every poll.
`archive/capture_views.py` has the laptop and phone endpoints; phone endpoints
authenticate with an `X-Phone-Token` header issued at join and are exempt from
CSRF checks. Unreviewed captures are stored under `captures/` in the staging
directory. The QR code is generated by `segno`. Tests patch
`django.utils.timezone.now` to exercise timeouts.

## Frontend assets

Pages extend `templates/base_page.html`. Shared JavaScript lives in
`archive/static/archive/js/base.js`, which provides `showMessage(text, level)`
for the toast pop-up and `fetchJSON(url, options)` for requests that send
Django's CSRF token. Django form fields render through
`templates/includes/form_field.html` with Bootstrap classes.

Type-to-search pickers use `archive/static/archive/js/picker.js` with the
`PickerSelect` widgets in `archive/forms.py`. Their JSON endpoints live under
`/api/` (`people/`, `languages/` and `document-types/`, each with a `new/`
POST endpoint). Creating a person returns `409` with possible matches by name
or alias unless `confirm` is set.

Pinned frontend libraries are vendored under `archive/static/archive/vendor/`
so the app works offline; no CDN or npm install is needed at runtime:

| Library | Version | Files from the npm package |
|---|---|---|
| Cash (`cash-dom`) | 8.1.5 | `dist/cash.min.js` |
| Bootstrap | 5.3.9 | `dist/css/bootstrap.min.css`, `dist/js/bootstrap.bundle.min.js` (with source maps) |
| Tom Select | 2.7.0 | `dist/js/tom-select.complete.min.js`, `dist/css/tom-select.bootstrap5.min.css` (with source maps) |
| Bootstrap Icons | 1.13.2 | `font/bootstrap-icons.min.css`, `font/fonts/bootstrap-icons.woff*` |

To upgrade one, fetch the new release with `npm pack <package>@<version>`,
copy the same files and its licence into a new version-named directory,
and update the paths in `templates/base_page.html` and the tests.

## Environment configuration

The application reads these environment variables at startup and refuses to
start if a value is invalid. No environment file is assumed or committed.

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required Django secret key. Startup fails if it is missing or blank. |
| `DJANGO_DEBUG` | Debug setting. Accepts `1`, `true`, `yes`, `on`, `0`, `false`, `no`, `off` (case-insensitive). Unset or empty means `false`; any other value is an error. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames or IP addresses (no schemes, ports, or paths), including the laptop's LAN address when needed. A leading dot such as `.local` matches subdomains. With debug off, requests are rejected unless the host is listed. |

Generate a local secret key and keep it out of source control:

```bash
export DJANGO_SECRET_KEY="$(python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())')"
```

Example non-secret local values:

```bash
export DJANGO_DEBUG=true
export DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.20
```

### Google Drive and storage variables

| Variable | Purpose |
|---|---|
| `GOOGLE_OAUTH_CLIENT_ID` | Desktop OAuth client ID from the Google Cloud project. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | Matching client secret. Keep out of source control. |
| `GOOGLE_DRIVE_REFRESH_TOKEN` | Printed by `manage.py drive_authorize`. Secret; treat like a password. |
| `GOOGLE_DRIVE_FOLDER_ID` | Archive root folder ID printed by `manage.py drive_authorize`. |
| `HEIRLOOM_PHONE_BASE_URL` | Optional origin used to build the phone join URL and QR code, for example `http://192.168.1.20:8000`. Must be an `http` or `https` URL with no path. If unset, the address of the laptop's browser request is used. |
| `HEIRLOOM_STAGING_DIR` | Optional local staging directory for photos awaiting upload; defaults to `staging/`. Created on demand. |
| `HEIRLOOM_DATABASE_PATH` | Optional SQLite file path; defaults to `db.sqlite3`. Relative paths are resolved from the repository root. |

With all four Google variables unset, Drive is not configured: the app runs and
uploads fail with a "Google Drive is not configured" error. The client ID and
secret alone are valid, because `drive_authorize` needs them before the token
and folder exist. Setting the refresh token or folder ID without both client
values stops startup with an error. Secret values are never logged or shown.

### Google setup (once)

After the `drive_authorize` command exists (Phase 2, step 3):

1. In <https://console.cloud.google.com/>, create a project (for example
   `Heirloom`) and enable the **Google Drive API**.
2. In **Google Auth Platform**, create the app (name `Heirloom`, audience
   **External**), add only the scope
   `https://www.googleapis.com/auth/drive.file`, and **Publish app** so it is
   **In production**. (Testing-mode refresh tokens expire after 7 days; with only
   this scope no verification is needed.) Publishing first needs the
   **Branding** page completed: add a domain you own under **Authorized
   domains** and enter homepage, privacy policy and terms of service links on
   it. Since the app is not reviewed, the pages need not exist yet. Leave the
   logo blank; uploading one triggers verification. If Google later asks about
   the links, create the pages.
3. Create a **Desktop app** OAuth client and copy the client ID and secret
   immediately. Keep them out of the repository.
4. Export `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`, then run
   `python manage.py drive_authorize`. Sign in as the account that will own the
   archive (use a private window if another Google account is signed in). It
   prints `GOOGLE_DRIVE_REFRESH_TOKEN` and `GOOGLE_DRIVE_FOLDER_ID`; store them
   with the other variables.
5. The owner may rename, move or share the `Heirloom archive` folder but must
   not delete it. Access can be revoked at
   <https://myaccount.google.com/permissions>; re-run
   `drive_authorize --folder-id <existing id>` for a new token.
6. For development, run step 4 with your own account and
   `--folder-name "Heirloom dev"`. The Cloud project and client are shared; only
   the token and folder ID differ between profiles.

### Development and real profiles

Keep development and the real archive apart. Each profile uses its own
database, staging directory, and Google token and folder; the client ID and
secret are shared. Databases (`*.sqlite3`) and `staging*/` directories are
ignored by Git.

```bash
# Development profile (your own Google account)
export HEIRLOOM_DATABASE_PATH=dev.sqlite3
export HEIRLOOM_STAGING_DIR=staging-dev
export GOOGLE_DRIVE_REFRESH_TOKEN=...   # your token
export GOOGLE_DRIVE_FOLDER_ID=...       # your "Heirloom dev" folder

# Real archive profile (defaults: db.sqlite3 and staging/)
unset HEIRLOOM_DATABASE_PATH HEIRLOOM_STAGING_DIR
export GOOGLE_DRIVE_REFRESH_TOKEN=...   # the owner's token
export GOOGLE_DRIVE_FOLDER_ID=...       # the real archive folder
```

Never share a staging directory between profiles: pending photos in it would be
uploaded to whichever Drive folder is configured at the time. Automated tests use
Django's throwaway test database and must override `HEIRLOOM_STAGING_DIR`
(`settings.HEIRLOOM_STAGING_DIR`) with a temporary directory.

Each database file tracks its migrations separately:

- a new database needs `python manage.py migrate` before first use;
- when new migrations are added, run `migrate` once per database (dev and
  real), with that profile's environment set;
- `migrate` acts on whichever database `HEIRLOOM_DATABASE_PATH` currently
  selects, so check the active profile first.

SQLite is opened with a 20 second timeout and immediate transactions, so
threaded `runserver` requests wait rather than failing with "database is
locked".

Do not expose the development server beyond the trusted local network.
