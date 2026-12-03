# Family document archive roadmap

## Goal and scope

Build a locally operated Django application for cataloguing family documents and their photographs. A laptop operator should be able to start a photography session, connect a phone, describe an item, and remotely capture one or more photographs to Google Drive. Initially, the app will run on an Ubuntu laptop on a trusted LAN, not public production hosting.

This roadmap records decisions made so far alongside outstanding questions. Resolve the relevant Phase 0 questions before committing to the remaining data schema, storage integration, or capture architecture. Later phases can be adjusted as implementation progresses.

## Phase 0: Questions and decisions

Record answers and rationale here before implementation; update the later phases to match. Unchecked recommendations are starting points, not final decisions.

### Archive and data model

- [x] **Items and photos:** An Item represents one document. It can have multiple pages or sides, represented by Photo records with a foreign key to the Item and an ordering field.
- [x] **People:** Each Item has at most one primary `person`, chosen at upload as appropriate (for example, the subject or creator), and any number of `associated_people` in a many-to-many relationship. An Item must have at least one primary or associated person. Enforce this when creating and editing an Item, including when its people are changed.
- [x] **Names:** Give Person `first_name` and `last_name`, and use a separate Alias model with a foreign key to Person for nicknames and other names. Each alias is an individual searchable record; searches for a name should find people and their documents through aliases as well as primary names.
- [x] **Dates:** Store the physical document date and an optional `associated_date` for an original document or event, such as the original behind a certified copy, directly on Item. Each has nullable integer year, month, and day fields, plus derived earliest and latest `DateField` values. Blank means unknown; a year alone, year and month, or full date is valid. Require a year before a month and a month before a day, and validate real calendar dates. Use a shared helper for validation and calculation, keeping the derived bounds in sync on every write. Display only the precision entered, without inventing a day. Date-range searches match when the possible bounds overlap the requested range; unknown dates do not match. Present simple optional date inputs during upload. Approximate dates and explicit ranges are not part of this initial representation.
- [x] **Transcription and translation:** Store at most one of each as optional item-wide text fields on Item.
- [x] **Location and languages:** `location` means the document's place of origin, not its storage location. Use optional free text so historical or uncertain place names can be entered without maintaining a place database. An Item may have multiple languages; use a searchable, reusable Language list and a many-to-many relationship, without requiring language codes initially.
- [x] **Other metadata:** Add `document_type` using a DocumentType model and add an Item `notes` field. Do not add the other proposed metadata for now.
- [x] **Deletion and duplicates:** Defer deletion and duplicate-merge workflows. Make reasonable Django `on_delete` choices during implementation while preserving the people requirement and avoiding implicit deletion of original Drive files.
- [x] **Search:** Make essentially all archive metadata and text searchable, including names and aliases, people, dates, locations, languages, document types, transcription, translation, and notes. Export is not currently in scope.

### Interface

- [x] **Item page:** The Item page is the app's central page and will later host photo capture. A single page shows an existing Item read-only, with an Edit button that switches it to editable fields; the same page creates new Items. It contains all Item metadata: title, both partial dates, description, location, transcription, translation, notes, document type, languages, primary person, and associated people, plus a photo section to be completed in Phase 3. After saving, the Item is shown in view mode on this page, ready for photos.
- [x] **Related records:** Select people, languages, and document types with type-to-search pickers; person searches match aliases as well as names. If no suitable record exists, create one from the Item page with a small background request that saves it immediately, so it remains available even if the Item is abandoned. The inline person form takes only first and last name and warns about possible matches by name or alias, but allows creating the person anyway. Aliases are managed on the person page.
- [x] **Other pages:** The home page is the Item list and search, with a prominent "New item" button. People have a list/search page and a person page for editing names, managing aliases, and listing items where they are the primary or an associated person. Languages and document types have no management pages for now; they are created inline only.

### Photography workflow

- [x] **Devices:** Target Android phones and Chrome, starting with a Pixel 10 and testing another Android phone when available. Use broadly supported browser capabilities rather than relying on features exclusive to recent phones. Prefer the rear camera; check camera permission, screen locking, and session reliability on actual devices and address compatibility issues as they arise.
- [x] **Capture workflow:** Enter and save a valid Item before adding photos; show validation errors for correction before capture. Optional metadata may remain blank, but the Item must meet all required validation, including having at least one person. On the laptop, trigger a photo, review the captured still, and choose to upload it or retake it. Repeat for subsequent pages or sides, preserving their order. A retake replaces the unconfirmed capture, not an already uploaded photo. The saved Item can exist before its first photo.
- [x] **Live preview:** Not required initially. Show the captured still for the laptop operator to review before deciding whether to upload or retake.
- [x] **Camera controls:** Start with automatic focus and exposure, the rear camera, and the highest practical supported capture resolution. Do not depend on device-specific manual controls in the initial workflow; add controls later if real-world use shows they are needed. Report camera or capture failures clearly.
- [x] **Joining and disconnection:** The laptop starts a session and displays a QR code for the phone to scan. The laptop operator must allow or deny the phone's join request; allow only one phone per session. If the phone disconnects, start a new session from the laptop rather than attempting automatic reconnection. Make the connected/disconnected and approval states clear.
- [x] **Photo quality:** Capture the best quality available through the supported phone/browser combination, preserving the original capture rather than downscaling or recompressing it for storage. Do not impose an application-level file-size limit; account for practical browser, network, host, and Drive limits and report failures explicitly. Confirm actual resolution and legibility on target devices.

### Google Drive and data safety

- [x] **Drive account and authorization:** The archive lives in the sister's personal Gmail My Drive. Use OAuth user credentials with a long-lived refresh token from a one-time sign-in by the sister, not a service account: service accounts have no My Drive storage quota and can only upload to Shared Drives, which require Google Workspace. Uploaded files are owned by, and count against the storage of, the sister's account.
- [x] **Scope and folder:** Request only the `https://www.googleapis.com/auth/drive.file` scope, which grants access only to files and folders the app creates. Because the app cannot see folders it did not create, the one-time setup command creates the archive root folder in her My Drive. She may then rename, move, and share it with family; the app keeps access through the stored folder ID. Because `drive.file` is a non-sensitive scope, the Google OAuth app can be published "In production" without Google verification, so the refresh token does not expire after 7 days as it would in Testing mode. The family manages protection and sharing of the folder.
- [x] **Library:** Do not use a Django storage backend. `django-googledrive-storage` has been unmaintained since 2021, depends on the deprecated `oauth2client`, and would hide the staging and status states this project needs. Use Google's official `google-api-python-client`, `google-auth`, and `google-auth-oauthlib` from a small app module.
- [x] **Drive layout:** Create one subfolder per Item inside the archive root and give files descriptive names. The app references files and folders by permanent Drive ID, never by path, so a later layout change is a one-off move command and does not break references.
- [x] **Credentials:** Supply tokens, API keys, and other application credentials via environment variables, not the repository. Handling exceptional cases such as revoked access is not a project priority beyond a clear error and re-running the setup command.
- [x] **Failed uploads:** Stage captures locally until Drive confirms upload. Show pending, failed, and uploaded states, retain failed captures, and provide a way to retry; do not report an upload as successful before confirmation. After Drive confirms an upload and its checksum, delete the local staged copy; the app then shows photos fetched from Drive.
- [x] **Backups and restores:** Out of scope for now. Local staging supports upload recovery but is not a backup.

### Hosting and access

- [x] **Host:** Initially run on the user's Ubuntu laptop, reachable by devices on the LAN. Django's development server is acceptable if it meets the workflow's needs. Running on the sister's computer, Docker, and a Raspberry Pi are possibilities to revisit later, not initial requirements.
- [x] **Phone camera access:** Solve the mobile browser's secure-context requirement as part of implementation. Investigate a locally trusted HTTPS certificate and an HTTPS-capable development server or local proxy; verify the chosen approach on Android Chrome and the target LAN. A certificate warning bypass alone may not establish a trusted secure context. Consider other approaches only if they work reliably on the target devices; do not assume ordinary LAN HTTP permits camera access.
- [x] **Access:** No app logins are required initially; any device on the trusted LAN may access the app. A phone still requires laptop approval to join a photography session. Do not expose the app directly to the internet; logins can be added later if needed.

## Development and style

- Use Python, Django, SQLite, Django templates, and JavaScript without a frontend framework. Use **Cash** instead of jQuery for terse, jQuery-style DOM selection, events, and manipulation; write `.on("click", fn)` rather than shortcut methods, and use `fetch` through the `base.js` helper rather than `$.ajax`. Vendor a pinned Cash build as a static file rather than loading it from a CDN. Use **Bootstrap 5** (its bundled JavaScript, no jQuery) for layout, the navbar, toasts for the message pop-up, modals, and form styling, and **Tom Select** with its Bootstrap 5 theme for type-to-search pickers, and **Bootstrap Icons** for icons. Vendor pinned builds of each as static files so the app works without internet access. Render Django form fields with a shared Bootstrap-styled field template rather than adding a form-rendering package. Avoid adding a frontend framework without a concrete reason.
- Format Python with Black and enforce it with a pre-commit hook. Keep configuration and dependency versions reproducible, and document the commands for contributors.
- Use clear, straightforward code, Django's built-in forms and validation where appropriate, and tests for behavior. Keep secrets in environment variables and out of source control.
- Do not use Django admin. Build the archive interface as ordinary application views and templates; no user login is required.
- **Templates:** All pages extend a project-level `templates/base_page.html`, added to `TEMPLATES["DIRS"]`. It holds the document head and body, includes `templates/includes/navbar.html` and a message pop-up in `templates/includes/messages.html`, and provides `title`, `extra_head`, `content`, and `inline_js` blocks. Place `inline_js` at the end of the body so page scripts can keep their JavaScript beside the related markup and run after the page content exists. Put app templates in `archive/templates/archive/` and reusable partials, such as the picker widget, in `archive/templates/archive/includes/`.
- **JavaScript and data:** Put shared behaviour in static files under `archive/static/archive/`, such as `js/base.js` for a `showMessage()` function and a fetch helper that sends Django's CSRF token, and `js/picker.js` for configuring Tom Select pickers, remote search, and inline creation. Use `inline_js` for page-specific code. Pass server data to JavaScript with Django's `json_script` filter or `data-` attributes rather than writing template variables into script text; keep `base.js` static rather than a rendered template. For example, `base_page.html` exposes pending Django messages with `json_script` for `base.js` to display, pages put endpoint URLs from `{% url %}` in `data-` attributes, and the fetch helper reads Django's CSRF token from the cookie or page. Show Django messages and JavaScript-triggered messages through the same pop-up.

## Phase 1: Django foundation and archive model

Implement these steps in order, keeping this phase focused on the local archive. Drive integration and camera capture belong to later phases.

### 1. Environment and project

- [x] Create a local virtual environment with `python3 -m venv .venv`, activate it with `source .venv/bin/activate`, and install the initial dependencies using its Python interpreter.
- [x] Record reproducible versions in dependency files: **Django** as the runtime dependency; **Black** and **pre-commit** as development dependencies. Install them in the virtual environment. No Google Drive, image-processing, HTTPS-server, jQuery, or Bootstrap package is required for Phase 1; add dependencies later only when their implementation needs them.
- [x] Configure Black and a Black pre-commit hook, install the hook with `pre-commit install`, and document how to run it against all files. Keep the hook's Black version aligned with the development dependency.
- [x] Use `django-admin startproject config .` and `python manage.py startapp archive` to create one Django project and one archive app. Register the app, configure SQLite, and use Django's default primary keys for stable record identifiers.
- [x] Do not register or route Django admin. Keep generated configuration only where needed for the application; do not introduce a login requirement.
- [x] Ensure `.venv`, the SQLite database, local media/staging files, secrets, and other generated runtime artifacts are ignored by Git. Document setup, migrations, running the development server, and the required environment variables in the README.

### 2. Environment configuration

The user will supply secrets through environment variables. Phase 1 needs:

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required Django secret key, generated locally and never committed. |
| `DJANGO_DEBUG` | Explicit local debug setting; document accepted boolean values. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames or IP addresses the app may serve, including the laptop's LAN address when needed. |

- [x] Read these from the environment, validate their values, and fail clearly if the secret key is missing. Document a safe way to generate a secret key and example non-secret local values. Do not commit credentials or assume an environment file exists.
- [x] Google Drive credentials and folder configuration are not needed in Phase 1; determine and document their exact environment variables when selecting the Phase 2 integration rather than guessing them now.

### 3. Models and migrations

Use the fields below as the Phase 1 contract. Text lengths and non-destructive `on_delete` choices can be selected during implementation. Optional text fields should accept blank values. No photo file is uploaded in this phase.

| Model | Fields and relationships |
|---|---|
| **Person** | `first_name` (required), `last_name` (optional); aliases are separate records. |
| **Alias** | `person` (foreign key to Person), `name` (required text, one nickname or other name per record). |
| **DocumentType** | `name` (required text). |
| **Language** | `name` (required text); no language code required. |
| **Item** | `title` (required), `person` (optional foreign key to Person), `associated_people` (many-to-many Person), `date` and `associated_date` components and bounds described below, `description`, `location` (origin), `languages` (many-to-many Language), `transcription`, `translation`, `document_type` (optional foreign key to DocumentType), and `notes`. Text fields other than `title` are optional. |
| **Photo** | `title`, `item` (required foreign key to Item), and `order` (integer for page/side ordering). The Drive file reference, upload status, and staging representation will be designed in Phase 2; do not require a local image field or install Pillow just to create the model. |

- [x] For each of `date` and `associated_date`, add nullable integer `_year`, `_month`, and `_day` fields and nullable derived `_earliest` and `_latest` DateFields, e.g. `date_year` and `associated_date_latest`. Use a shared helper to validate calendar dates and compute bounds. All components and bounds are null for an unknown date. Do not expose the derived fields for manual editing.
- [x] Recompute bounds on supported Item writes and guard against partial updates leaving them stale. Treat bulk updates or other paths that bypass this logic explicitly rather than assuming Django automatically calls model validation.
- [x] Validate that an Item has a primary person, at least one associated person, or both. Because many-to-many values are saved separately, validate the submitted selection before committing the Item and its relationships together; also protect supported edits that could remove the last person. Do not assume a simple database check constraint can enforce this across a many-to-many table.
- [x] Define deterministic Photo ordering within an Item and test it. Choose sensible relationship deletion behavior that does not silently violate the people requirement or delete Drive originals; deletion and merging interfaces remain out of scope.
- [x] Generate and apply the initial migrations.

### 4. Archive interface and search

Build the pages described in Phase 0 under **Interface** with ordinary Django forms, views, URLs, and templates, using vanilla JavaScript only where needed.

- [x] **Base template and shared assets:** Configure the project template directory and static files, vendor pinned Cash, Bootstrap 5, Tom Select, and Bootstrap Icons builds, then create the base template, navbar, message pop-up, Bootstrap form field template, and `base.js` described in **Development and style**.
- [x] **Item page:** Create, view, and edit an Item on one page. View mode is read-only with an Edit button; create and edit modes show all Item fields. Include a placeholder photo section for Phase 3. After saving, show the Item in view mode.
- [x] **Pickers and inline creation:** Add Tom Select pickers for the primary person, associated people, languages, and document type, backed by small search endpoints; person search matches names and aliases. Add background create endpoints that save a new person (first and last name only), language, or document type immediately and add it to the picker. Before creating a person, show possible matches by name or alias in a Bootstrap modal and allow creating anyway. Validate these requests with Django forms, return errors to the page, and include Django's CSRF token.
- [x] Save an Item only after its required data and people selection validate; show useful errors and preserve submitted input, including picker selections. A valid Item may be saved before it has photos.
- [x] **People pages:** Add a people list/search page and a person page for editing names, adding, editing, and removing individual aliases, and listing items where the person is primary or associated.
- [x] **Home page:** Make the Item list/search the home page, with a prominent "New item" button. Do not add management pages for languages or document types yet.
- [x] Provide initial search across Item metadata and text, people and aliases, languages, and document types. Include date-range filters for both document and associated dates: match items whose derived bounds overlap the requested range, excluding unknown dates. Display dates at their entered precision.
- [x] Leave photo capture, file uploads, Drive access, and polished browsing enhancements to later phases.

### 5. Verification

- [x] Add Django tests for model and form validation, person/alias and Item workflows, at-least-one-person enforcement on create and edit, photo ordering, search, and date-range overlap. Cover unknown, year-only, month-level, exact, leap-day, and invalid dates, plus updates to derived bounds.
- [x] Run migrations on a fresh SQLite database, Django's system checks and targeted tests, and the Black pre-commit hook. Document the commands and any local setup required.

**Exit:** The project runs locally without Django admin; valid Items and People can be created, found, edited, and persisted, including aliases, partial dates, and the required people relationship.

## Phase 2: Drive storage and upload recovery

Implement the steps below in order. See Phase 0 **Google Drive and data safety** for the decisions behind them. Phase 2 builds the staging and upload service plus a plain file-upload form on the Item page. The form is the test entry point for this phase and a lasting fallback for photos taken elsewhere. Phase 3 reuses the same service for phone captures. The app must still run and pass tests with no Google configuration; only uploads need it.

### 1. Manual Google setup (done by the user, not an agent)

Do this once, after the `drive_authorize` command in step 3 exists. Any Google account can own the Cloud project; only the final sign-in must be the sister's account. Google renames console menus occasionally; the names below match the "Google Auth Platform" console.

1. Go to <https://console.cloud.google.com/>, sign in, and create a project, for example `Heirloom`.
2. In **APIs & Services → Library**, search for **Google Drive API** and click **Enable**.
3. Open **Google Auth Platform** (also reachable as **APIs & Services → OAuth consent screen**) and click **Get started**. Enter app name `Heirloom` and a support email, choose **Audience: External**, add a contact email, accept the policy, and create.
4. Under **Data Access → Add or remove scopes**, add `https://www.googleapis.com/auth/drive.file` ("See, edit, create, and delete only the specific Google Drive files you use with this app") and save. Do not add any other Drive scope.
5. Under **Audience**, click **Publish app** so the status is **In production**. With only `drive.file`, no verification is needed. Do not leave it in **Testing**: testing refresh tokens expire after 7 days.
6. Under **Clients → Create client**, choose application type **Desktop app**, name it `Heirloom laptop`, and create it. Copy the **Client ID** and **Client secret** immediately, or download the JSON, because the secret may not be shown again. Keep them out of the repository.
7. On the laptop, export `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` (see step 2), then run `python manage.py drive_authorize`. A browser opens on the laptop. The sister signs in with her account; use a private window if another Google account is already signed in. She approves access, and the command prints `GOOGLE_DRIVE_REFRESH_TOKEN` and `GOOGLE_DRIVE_FOLDER_ID`. Store them with the other environment variables; the refresh token is a password-equivalent secret.
8. In her Drive, the sister can rename, move, or share the new `Heirloom archive` folder with family. Do not delete it. To revoke access later, she can remove "Heirloom" at <https://myaccount.google.com/permissions>; re-running `drive_authorize --folder-id <existing id>` issues a new token for the existing folder.
9. **Development:** Before the real setup, a developer can run step 7 with their own Google account, using `--folder-name "Heirloom dev"` and the dev profile from step 2. The Cloud project and client are shared; only the refresh token and folder ID differ between profiles.

### 2. Dependencies and configuration

- [x] Add `google-api-python-client`, `google-auth`, and `google-auth-oauthlib` to `requirements.txt`, pinned to exact versions. Versions current when this was written: 2.202.0, 2.63.2, and 1.5.0. Do not add `django-storages`, `django-googledrive-storage`, or `oauth2client`. Pillow is still not needed.
- [x] Read the following in `config/env.py` and `config/settings.py`, with tests in the existing style:

| Variable | Purpose |
|---|---|
| `GOOGLE_OAUTH_CLIENT_ID` | Desktop OAuth client ID from setup step 6. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | Matching client secret. Treat as a secret. |
| `GOOGLE_DRIVE_REFRESH_TOKEN` | Printed by `drive_authorize`. Secret. |
| `GOOGLE_DRIVE_FOLDER_ID` | Archive root folder ID printed by `drive_authorize`. |
| `HEIRLOOM_STAGING_DIR` | Optional local staging directory; defaults to `BASE_DIR / "staging"` (already Git-ignored). Create it on demand. |
| `HEIRLOOM_DATABASE_PATH` | Optional SQLite file path; defaults to `BASE_DIR / "db.sqlite3"`. Relative paths resolve against `BASE_DIR`. |

- [x] **Separate dev and real archives:** Manual development against a developer's own Drive must not share a database or staging directory with the real archive. Pending dev photos in a shared staging directory could be uploaded to the real Drive by `upload_pending`, and dev Items keep Drive folder IDs from the dev account. Add `*.sqlite3`, `*.sqlite3-journal`, and `/staging*/` to `.gitignore`. In the README, document a dev profile (for example `HEIRLOOM_DATABASE_PATH=dev.sqlite3`, `HEIRLOOM_STAGING_DIR=staging-dev`, and the developer's own Google token and folder) alongside the real archive profile. Automated tests already use Django's throwaway test database and must override the staging directory with a temporary directory. The README must also explain that each database file tracks its migrations separately:
  - a new database needs `python manage.py migrate` before first use;
  - when new migrations are added, run `migrate` once per database (dev and real), with that profile's environment set;
  - `migrate` acts on whichever database `HEIRLOOM_DATABASE_PATH` currently selects, so check the active profile first.

- [x] All four Google variables unset means Drive is not configured. The app runs and uploads fail with a clear "Google Drive is not configured" error. The client ID and secret alone are valid, because `drive_authorize` needs them before the other two exist. Setting a refresh token or folder ID without both client values raises `ImproperlyConfigured` at startup. Never log or display secret values.
- [x] Runserver handles requests in threads and uploads write status to SQLite. Set the SQLite `OPTIONS` to `{"timeout": 20, "transaction_mode": "IMMEDIATE"}` to avoid "database is locked" errors.
- [x] Document the variables, the manual setup from step 1, and the commands in the README. Replace the README's "Planned for Phase 2 (not yet implemented)" subsection with final documentation.

### 3. Drive client and `drive_authorize` command

- [x] Create `archive/drive.py` with a thin `DriveClient` class. It is the only code that imports Google libraries, so tests can substitute an in-memory `FakeDriveClient`. Build credentials as `google.oauth2.credentials.Credentials(token=None, refresh_token=..., client_id=..., client_secret=..., token_uri="https://oauth2.googleapis.com/token", scopes=[DRIVE_FILE_SCOPE])` and a service with `googleapiclient.discovery.build("drive", "v3", credentials=..., cache_discovery=False)`. Service objects are not thread-safe, so create a new `DriveClient` per operation or request rather than sharing one globally. Provide a `get_drive_client()` factory that raises a clear error when Drive is not configured.
- [x] `DriveClient` methods:
  - `generate_id()` uses `files().generateIds(count=1, space="drive", type="files")`.
  - `get_file(file_id)` returns metadata (`id, name, mimeType, md5Checksum, size, trashed, parents`) or `None` on a 404.
  - `create_folder(file_id, name, parent_id)` creates a folder with mimeType `application/vnd.google-apps.folder`.
  - `upload_file(file_id, name, parent_id, path, mimetype, app_properties)` uses `MediaFileUpload(path, mimetype=..., resumable=True, chunksize=8 * 1024 * 1024)` and calls `next_chunk()` until done, requesting `fields="id,md5Checksum,size"`.
  - `open_media(file_id)` returns a streaming response for `alt=media` using `google.auth.transport.requests.AuthorizedSession`.
  - `create_folder` and `upload_file` treat HTTP 409 (ID already used) as "already exists" and return `get_file(file_id)`.
- [x] The app must never call Drive delete, trash, or permission-changing endpoints. Add a test or comment guarding this.
- [x] Add the `archive/management/commands/drive_authorize.py` management command:
  - Use `google_auth_oauthlib.flow.InstalledAppFlow.from_client_config` with the env client ID and secret, `auth_uri` `https://accounts.google.com/o/oauth2/auth`, `token_uri` `https://oauth2.googleapis.com/token`, and the `drive.file` scope.
  - Call `run_local_server(port=0, access_type="offline", prompt="consent")` to guarantee a refresh token. Support `--no-browser`, which prints the URL to open on the same laptop.
  - Unless `--folder-id` is given, create a folder named `Heirloom archive` in the user's My Drive root (or `--folder-name`).
  - Print the two `export` lines for the refresh token and folder ID, with a warning to keep the token secret.
  - Verify the folder is reachable with the new credentials before printing success.

### 4. Model changes and migration

Add these fields and generate a migration; existing Photo rows (there should be none) become `failed` with an explanatory error.

| Model | New fields |
|---|---|
| **Item** | `drive_folder_id` (`CharField`, blank): the Item's Drive subfolder ID, set the first time a photo of the Item uploads. Not user-editable. |
| **Photo** | `upload_id` (`UUIDField`, default `uuid.uuid4`, unique, not editable), `status` (`TextChoices`: `pending`, `uploading`, `uploaded`, `failed`; default `pending`; indexed), `staged_file` (`FileField`, blank, using a callable returning a `FileSystemStorage` rooted at the staging directory; name `<upload_id><ext>`), `original_filename`, `content_type`, `size` (`PositiveBigIntegerField`), `md5` (32 hex characters, computed during staging), `drive_file_id` (blank), `upload_attempts` (default 0), `upload_started_at` and `uploaded_at` (nullable `DateTimeField`), and `upload_error` (`TextField`, blank). |

- [x] Add a `CheckConstraint` requiring `drive_file_id` to be non-empty when `status` is `uploaded`.
- [x] Record Drive IDs with conditional queryset updates such as `Item.objects.filter(pk=..., drive_folder_id="").update(...)` so concurrent requests cannot overwrite each other. Re-read the row afterwards. These updates do not touch the date fields, so skipping `Item.save()` is safe here; note this beside the code.
- [x] Keep `Photo.item` as `PROTECT`. Deletion workflows remain deferred.

### 5. Staging and upload service

Put these in `archive/photos.py` (or similar) as plain functions that Phase 3 will call:

- [x] `stage_photo(item, uploaded_file, title="") -> Photo` streams the upload to a temporary file in the staging directory while computing MD5 and size. It then calls `fsync`, moves the file into place with `os.replace`, and creates the Photo with status `pending` and `order` set to one more than the Item's highest existing order (or 0), inside a transaction. Accept `image/*` content types only. Do not resize or recompress, and do not set an app-level size limit. If the database write fails, remove the staged file.
- [x] `upload_photo(photo, client=None) -> Photo` runs synchronously in the caller's thread:
  1. **Claim** the photo with one conditional update: set `status=uploading`, `upload_started_at=now`, increment `upload_attempts`, and clear `upload_error`. It matches only if `status` is `pending` or `failed`, or `uploading` with `upload_started_at` older than `STALE_UPLOAD_MINUTES = 15`. If no row matches, return the current state without uploading; this prevents duplicate concurrent uploads.
  2. **Item folder:** If `item.drive_folder_id` is empty, store `client.generate_id()` with a conditional update. If `get_file` returns `None`, create the folder with that ID inside `GOOGLE_DRIVE_FOLDER_ID`, named `"{item.pk:05d} {item.title}"`.
  3. **File ID:** If `photo.drive_file_id` is empty, store a generated ID before uploading. Pre-generated IDs make retries idempotent: a retry cannot create a second copy.
  4. **Check first:** Call `get_file(photo.drive_file_id)`. If it exists, the earlier attempt reached Drive even if its response was lost; skip to verification. If not, upload the staged file. If the staged file is missing at this point, fail with a clear error.
  5. **Upload** with name `"{item.pk:05d}-{order:02d} {item.title}{ext}"`, the Item folder as parent, and `appProperties` `{"heirloom_item_id": ..., "heirloom_upload_id": ...}` to aid future recovery. Sanitise `/` and control characters in names and truncate titles to keep names under 150 characters.
  6. **Verify** that Drive's `md5Checksum` and `size` match the local values and that the file is not trashed. On a match, set `status=uploaded` and `uploaded_at`. After the transaction commits, delete the staged file and clear `staged_file`. On a mismatch, set `failed` with a clear error, clear `drive_file_id` so the next retry uploads under a fresh ID, and keep the local file. For a trashed file, ask the user to restore it from Drive's trash.
  7. On any exception (`HttpError`, `google.auth.exceptions.RefreshError` or `TransportError`, `OSError`, timeouts, or Drive not configured), set `failed` with a short, user-facing `upload_error` and keep the staged file. Log the full exception without secrets. For a `RefreshError`, tell the user to re-run `drive_authorize`.
- [x] Never mark `uploaded` without a successful verification response from Drive.

### 6. Views, Item page, and recovery command

- [x] **Stage:** `POST /items/<pk>/photos/` takes a multi-file `<input type="file" accept="image/*" multiple>` form in the Item page's photo section. It stages each file in submitted order, then redirects back to the Item page. Staging must return quickly; it does not upload.
- [x] **Upload or retry:** `POST /photos/<pk>/upload/` calls `upload_photo` and returns JSON: `id`, `status`, `upload_error`, `drive_url`. On load, the Item page JavaScript uploads each `pending` photo one at a time through this endpoint. Show status badges (pending, uploading, uploaded, failed with the error), a **Retry** button on failed photos, and a toast for failures. Use the `base.js` fetch helper and pass URLs through `data-` attributes.
- [x] **Photo file:** `GET /photos/<pk>/file/` serves the staged file with `FileResponse` when present. Otherwise, for an uploaded photo, it streams from Drive with `StreamingHttpResponse` and `Cache-Control: private, max-age=86400`, because content never changes for a photo. It returns 404 otherwise.
- [x] **Item page display:** Show photos in order as lazy-loaded `<img>` elements using the photo file endpoint, with an "Open in Drive" link to `https://drive.google.com/file/d/<id>/view`. That link works for anyone the folder is shared with. Thumbnails are a Phase 4 concern.
- [x] **Recovery command:** Add `python manage.py upload_pending`, which uploads every `pending`, `failed`, and stale `uploading` photo in order and prints a summary. It is used after an outage or crash.

### 7. Verification

- [x] Add tests using `FakeDriveClient` and a temporary `HEIRLOOM_STAGING_DIR` (`override_settings`). Do not make real network calls in tests. Cover:
  - environment validation, including partial configuration;
  - staging (checksum, ordering, and non-image rejection);
  - a successful upload that deletes the staged file and creates the Item folder once across two photos;
  - an API failure that keeps the file, records the error, and succeeds on retry;
  - a lost response, where the file already exists on Drive and a retry verifies without re-uploading;
  - a checksum mismatch;
  - a missing staged file;
  - claim locking, with a second call while uploading doing nothing;
  - stale `uploading` recovery;
  - "not configured" behaviour;
  - the photo file view from staging and from Drive;
  - the upload endpoint's JSON;
  - `upload_pending`.
- [ ] With real credentials and a non-sensitive test Item, do a manual check and record the results in the README:
  - upload two photos and confirm the Item subfolder, names, and order in Drive and in the app;
  - check that the downloaded file's MD5 matches the original;
  - disconnect the network mid-upload, confirm the failure state and kept file, reconnect, and retry;
  - stop the server during an upload, restart, and run `upload_pending`;
  - rename and move the archive folder in Drive and confirm uploads still work.
- [x] Run `manage.py check`, the targeted tests, and the Black pre-commit hook.

**Exit:** A selected file is staged locally, reaches the Item's subfolder in the sister's Drive with a verified checksum, and stays linked to the right Photo. The local copy is deleted only after verification. A failed or interrupted upload is visible and can be retried without creating duplicates.

## Phase 3: Laptop and phone capture session

- [ ] Build the laptop workflow to save a valid Item, start/end a session, approve or deny a QR-joined phone, see connection and upload status, review each captured still, and choose upload or retake before continuing to the next ordered photo.
- [ ] Build the phone joining and camera page, including permission requests, rear-camera selection, explicit connection state, and handling of disconnects or expired sessions. Start a new session after a disconnect.
- [ ] Implement high-quality remote capture and still review using a suitable transport, automatic camera settings, and the original capture. Live preview and manual camera controls are not required initially. Keep unconfirmed captures out of the Photo table; when the operator chooses upload, call Phase 2's `stage_photo` then `upload_photo`, so a retake never touches an uploaded photo.
- [ ] Protect session joining and state-changing operations according to the Phase 0 access decision. Avoid exposing private archive data unnecessarily to the phone.
- [ ] Exercise the full workflow on the actual laptop and phone, including denied pairing, failed upload, disconnection and new-session recovery, page refresh, duplicate capture requests, retakes, and multi-page documents.

**Exit:** An operator can connect the phone once, catalogue and photograph an item from the laptop, and reliably see whether every photo was saved.

## Phase 4: Browse, refine, and deploy

- [ ] Complete the agreed browsing, filtering, search, person/alias lookup, and text editing workflows.
- [ ] Document running the app on Ubuntu over the LAN, including persistent database and staging storage, Drive configuration, HTTPS trust on the phone, startup, and shutdown. Defer Windows, Docker, and Raspberry Pi deployment.
- [ ] Document the operator workflow, configuration, troubleshooting, and access boundaries in plain language.
- [ ] Run an end-to-end rehearsal on the target network with representative non-sensitive documents; verify photo legibility, ordering, metadata, Drive access, and upload retry.
- [ ] Address usability or reliability issues found in the rehearsal before digitising irreplaceable material.

**Exit:** The household can start the app, capture and retrieve a document, and retry a failed upload using the documented procedure.

## Possible later enhancements

- Richer person relationships, deletion workflows, and duplicate merging.
- Multiple transcriptions or translations, revision history, and per-page text if not needed initially.
- OCR-assisted transcription, with human review.
- Live preview, more camera controls, image correction, and batch capture if not included in the first workflow.
- More advanced search, bulk editing, and portable archive export if needed later.
- Running on the sister's computer, Docker or Raspberry Pi hosting, and app logins if needed.
- Renaming an Item's Drive subfolder when its title changes, local thumbnails, and a command to change the Drive layout if needed.

## Reference: skipped feasibility phase

The following is retained as historical reference only, not a phase or prerequisite in the workflow. Relevant checks can be performed during implementation.

- [ ] On the Ubuntu laptop and Android phone, establish a LAN address and a trusted secure context for the app, then prove that the phone can grant camera access. Check network isolation and firewall settings if connectivity fails.
- [ ] Prove that a laptop can approve a QR-joined phone and trigger a high-quality capture without touching the phone after connection. Check screen locking, disconnection and starting a new session, and the actual target browsers.
- [ ] Test rear-camera selection, automatic focus and exposure, captured-still review, and achievable resolution on those devices. Record limitations and choose a transport appropriate to the workflow; live streaming is not required.
- [ ] Prove the chosen Google Drive authorization and upload path to the shared folder, including local staging and a failed upload.
- [ ] Resolve any Phase 0 decisions affected by the results before building the full workflow.

**Exit:** A documented, workable capture, connection, and storage approach on the intended devices, or a revised scope agreed before continuing.
