# Family document archive roadmap

## Goal and scope

Build a locally operated Django application for cataloguing family documents and their photographs. A laptop operator should be able to start a photography session, connect a phone, describe an item, and remotely capture one or more photographs to Google Drive. Initially, the app will run on an Ubuntu laptop on a trusted LAN, not public production hosting.

This roadmap records decisions made so far alongside outstanding questions. Resolve the relevant Phase 0 questions before committing to the remaining data schema, storage integration, or capture architecture. Later phases can be adjusted as implementation progresses.

**Who does each task:** Tasks marked **[User]** are for the project owner to do by hand. They need real accounts, devices, networks, or secrets, such as Google Cloud setup, signing in, setting environment variables, running the server on the LAN, configuring phones, and testing on real devices. Coding agents must not attempt **[User]** tasks or tick them off. Agents may write the code and documentation those tasks depend on. When blocked by an unfinished **[User]** task, an agent should stop and say what the user needs to do. Unmarked tasks are for coding agents.

## Phase 0: Questions and decisions

Record answers and rationale here before implementation; update the later phases to match. Unchecked recommendations are starting points, not final decisions.

### Archive and data model

- [x] **Items and photos:** An Item represents one document. It can have multiple pages or sides, represented by Photo records with a foreign key to the Item and an ordering field.
- [x] **People:** Each Item has at most one primary `person`, chosen at upload as appropriate (for example, the subject or creator), and any number of `associated_people` in a many-to-many relationship. An Item must have at least one primary or associated person. Enforce this when creating and editing an Item, including when its people are changed.
- [x] **Names:** Give Person `first_name` and `last_name`, and use a separate Alias model with a foreign key to Person for nicknames and other names. Each alias is an individual searchable record; searches for a name should find people and their documents through aliases as well as primary names.
- [x] **Dates:** Store the physical document date and an optional `associated_date` for an original document or event, such as the original behind a certified copy, directly on Item. Each has nullable integer year, month, and day fields, plus derived earliest and latest `DateField` values. Blank means unknown; a year alone, year and month, or full date is valid. Require a year before a month and a month before a day, and validate real calendar dates. Use a shared helper for validation and calculation, keeping the derived bounds in sync on every write. Display only the precision entered, without inventing a day. Date-range searches match when the possible bounds overlap the requested range; unknown dates do not match. Present simple optional date inputs during upload. Approximate dates are not represented. *(Later added: an optional end date, with its own `_end_year`, `_end_month` and `_end_day` components, turns either date into an explicit range such as 1900 – 1908 or 1923-01 – 1923-06. The end must come after the start, the bounds run from the start's earliest to the end's latest, and range search works unchanged.)*
- [x] **Transcription and translation:** Store at most one of each as optional item-wide text fields on Item.
- [x] **Location and languages:** `locations` are places connected to the document, such as where a letter was sent from and to, not its storage location. An Item may have multiple locations; use a searchable, reusable Location list of free-text names (so historical or uncertain place names can be entered) and a many-to-many relationship. An Item may have multiple languages; use a searchable, reusable Language list and a many-to-many relationship, without requiring language codes initially.
- [x] **Other metadata:** Add `document_type` using a DocumentType model and add an Item `notes` field. Do not add the other proposed metadata for now.
- [x] **Deletion and duplicates:** Defer deletion and duplicate-merge workflows. Make reasonable Django `on_delete` choices during implementation while preserving the people requirement and avoiding implicit deletion of original Drive files.
- [x] **Search:** Make essentially all archive metadata and text searchable, including names and aliases, people, dates, locations, languages, document types, transcription, translation, and notes. Export is not currently in scope.

### Interface

- [x] **Item page:** The Item page is the app's central page and will later host photo capture. A single page shows an existing Item read-only, with an Edit button that switches it to editable fields; the same page creates new Items. It contains all Item metadata: title, both partial dates, description, locations, transcription, translation, notes, document type, languages, primary person, and associated people, plus a photo section to be completed in Phase 3. After saving, the Item is shown in view mode on this page, ready for photos.
- [x] **Related records:** Select people, languages, and document types with type-to-search pickers; person searches match aliases as well as names. If no suitable record exists, create one from the Item page with a small background request that saves it immediately, so it remains available even if the Item is abandoned. The inline person form takes only first and last name and warns about possible matches by name or alias, but allows creating the person anyway. Aliases are managed on the person page.
- [x] **Other pages:** The home page is the Item list and search, with a prominent "New item" button. People have a list/search page and a person page for editing names, managing aliases, and listing items where they are the primary or an associated person. Languages and document types have no management pages for now; they are created inline only.

### Photography workflow

- [x] **Devices:** Target Android phones and Chrome, starting with a Pixel 10 and testing another Android phone when available. Use broadly supported browser capabilities rather than relying on features exclusive to recent phones. Prefer the rear camera; check camera permission, screen locking, and session reliability on actual devices and address compatibility issues as they arise.
- [x] **Capture workflow:** Enter and save a valid Item before adding photos; show validation errors for correction before capture. Optional metadata may remain blank, but the Item must meet all required validation, including having at least one person. On the laptop, trigger a photo, review the captured still, and choose to upload it or retake it. Repeat for subsequent pages or sides, preserving their order. A retake replaces the unconfirmed capture, not an already uploaded photo. The saved Item can exist before its first photo.
- [x] **Live preview:** Not required initially. Show the captured still for the laptop operator to review before deciding whether to upload or retake.
- [x] **Camera controls:** Start with automatic focus and exposure, the rear camera, and the highest practical supported capture resolution. Do not depend on device-specific manual controls in the initial workflow; add controls later if real-world use shows they are needed. *(Later added: real use showed exposure drifting between pages, so the Connect phone page can lock exposure and white balance where the phone supports it.)* Report camera or capture failures clearly.
- [x] **Joining and disconnection:** The laptop starts a session and displays a QR code for the phone to scan. The laptop operator must allow or deny the phone's join request; allow only one phone per session. If the phone disconnects, start a new session from the laptop rather than attempting automatic reconnection. Make the connected/disconnected and approval states clear.
- [x] **Photo quality:** Capture the best quality available through the supported phone/browser combination, preserving the original capture rather than downscaling or recompressing it for storage. Do not impose an application-level file-size limit; account for practical browser, network, host, and Drive limits and report failures explicitly. Confirm actual resolution and legibility on target devices.

### Google Drive and data safety

- [x] **Drive account and authorization:** The archive lives in the sister's personal Gmail My Drive. Use OAuth user credentials with a long-lived refresh token from a one-time sign-in by the sister, not a service account: service accounts have no My Drive storage quota and can only upload to Shared Drives, which require Google Workspace. Uploaded files are owned by, and count against the storage of, the sister's account.
- [x] **Scope and folder:** Request only the `https://www.googleapis.com/auth/drive.file` scope, which grants access only to files and folders the app creates. Because the app cannot see folders it did not create, the one-time setup command creates the archive root folder in her My Drive. She may then rename, move, and share it with family; the app keeps access through the stored folder ID. Because `drive.file` is a non-sensitive scope, the Google OAuth app can be published "In production" without Google verification, so the refresh token does not expire after 7 days as it would in Testing mode. The family manages protection and sharing of the folder.
- [x] **Library:** Do not use a Django storage backend. `django-googledrive-storage` has been unmaintained since 2021, depends on the deprecated `oauth2client`, and would hide the staging and status states this project needs. Use Google's official `google-api-python-client`, `google-auth`, and `google-auth-oauthlib` from a small app module.
- [x] **Drive layout:** Create one subfolder per Item inside the archive root and give files descriptive names. The app references files and folders by permanent Drive ID, never by path, so a later layout change is a one-off move command and does not break references.
- [x] **Credentials:** Supply tokens, API keys, and other application credentials via environment variables, not the repository. Handling exceptional cases such as revoked access is not a project priority beyond a clear error and re-running the setup command.
- [x] **Failed uploads:** Stage captures locally until Drive confirms upload. Show pending, failed, and uploaded states, retain failed captures, and provide a way to retry; do not report an upload as successful before confirmation. After Drive confirms an upload and its checksum, delete the local staged copy; the app then shows photos fetched from Drive.
- [x] **Backups and restores:** Back up the SQLite database, which holds all metadata, to a `Backups` subfolder of the Drive archive. Phase 4 adds a backup command that the start script runs when the server stops, plus documented manual restore. Photo originals already live in Drive. Local staging supports upload recovery but is not a backup. Automated restore, backup pruning, and off-Drive copies are out of scope.

### Hosting and access

- [x] **Host:** Initially run on the user's Ubuntu laptop, reachable by devices on the LAN. Django's development server is acceptable if it meets the workflow's needs. Running on the sister's computer, Docker, and a Raspberry Pi are possibilities to revisit later, not initial requirements.
- [x] **Phone camera access:** Chrome only allows camera access from a secure context. Implement the Chrome flag approach: on each phone, enable `chrome://flags/#unsafely-treat-insecure-origin-as-secure` for the laptop's plain-HTTP origin, for example `http://192.168.1.20:8000`, and serve the app with Django's `runserver 0.0.0.0:8000`. This needs no certificates or extra server, but it relies on an experimental Chrome flag and must be updated when the laptop's LAN address changes. A locally trusted certificate (mkcert plus a Caddy HTTPS proxy, with the CA installed on each phone) is documented in Phase 3 as a fallback only. Do not implement it unless the flag stops working. A certificate warning bypass alone does not establish a secure context.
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
| **Item** | `title` (required), `person` (optional foreign key to Person), `associated_people` (many-to-many Person), `date` and `associated_date` components and bounds described below, `description`, `locations` (many-to-many Location), `languages` (many-to-many Language), `transcription`, `translation`, `document_type` (optional foreign key to DocumentType), and `notes`. Text fields other than `title` are optional. |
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

### 1. [User] Manual Google setup

**[User]** The project owner does every step in this section by hand; coding agents only keep the README instructions in step 2 accurate. Do this once, after the `drive_authorize` command in step 3 exists. Any Google account can own the Cloud project; only the final sign-in must be the sister's account. Google renames console menus occasionally; the names below match the "Google Auth Platform" console.

1. Go to <https://console.cloud.google.com/>, sign in, and create a project, for example `Heirloom`.
2. In **APIs & Services → Library**, search for **Google Drive API** and click **Enable**.
3. Open **Google Auth Platform** (also reachable as **APIs & Services → OAuth consent screen**) and click **Get started**. Enter app name `Heirloom` and a support email, choose **Audience: External**, add a contact email, accept the policy, and create.
4. Under **Data Access → Add or remove scopes**, add `https://www.googleapis.com/auth/drive.file` ("See, edit, create, and delete only the specific Google Drive files you use with this app") and save. Do not add any other Drive scope.
5. Under **Audience**, click **Publish app** so the status is **In production**. With only `drive.file`, no verification is needed. Do not leave it in **Testing**: testing refresh tokens expire after 7 days. Publishing requires a completed **Branding** page first: add a domain you own under **Authorized domains** and fill in the homepage, privacy policy, and terms of service links on that domain. Because the app is not submitted for review, those pages need not exist yet and no logo is needed; leave the logo blank, because uploading one triggers verification. If Google later asks about the links, create the pages.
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
- [x] The app must never call Drive delete, trash, or permission-changing endpoints. Add a test or comment guarding this. *(Later relaxed: `trash_file` moves a single photo's file to Drive's trash when the operator deletes that photo; permanent delete, empty-trash and permission calls remain forbidden.)*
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
- [x] Keep `Photo.item` as `PROTECT`. Deletion workflows remain deferred. *(Later added: `POST /photos/<pk>/delete/` deletes one photo and its capture record, removes any staged file, and trashes its Drive copy. It is refused while an upload is running, and the photo is kept if Drive cannot be reached.)*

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
- [ ] **[User]** With real credentials and a non-sensitive test Item, do this manual check and record the results in the README, or give them to an agent to write up:
  - upload two photos and confirm the Item subfolder, names, and order in Drive and in the app;
  - check that the downloaded file's MD5 matches the original;
  - disconnect the network mid-upload, confirm the failure state and kept file, reconnect, and retry;
  - stop the server during an upload, restart, and run `upload_pending`;
  - rename and move the archive folder in Drive and confirm uploads still work.
- [x] Run `manage.py check`, the targeted tests, and the Black pre-commit hook.

**Exit:** A selected file is staged locally, reaches the Item's subfolder in the sister's Drive with a verified checksum, and stays linked to the right Photo. The local copy is deleted only after verification. A failed or interrupted upload is visible and can be retried without creating duplicates.

## Phase 3: Laptop and phone capture session

Implement the steps below in order. They build on Phase 2's `archive/photos.py` (`stage_photo`, `upload_photo`) and the Item page photo section. Phase 0 **Photography workflow** and **Hosting and access** record the decisions behind this phase. The design decisions below are starting points; revise them here if device testing shows a problem.

**Design decisions**

- **Transport:** Use plain HTTP short polling through Django: the phone polls for capture requests and the laptop polls for state. Each client waits for a response before scheduling its next poll one second later, so polls never overlap. Do not add WebSockets, Django Channels, or an ASGI server. Polling works with `runserver`, is easy to test, and a delay of a second or two before a capture is acceptable.
- **Session scope:** Allow one active capture session at a time across the whole app. It is not tied to an Item, so the phone stays connected while the operator moves between Items. Starting a new session ends any existing one.
- **Phone screen:** The phone shows its own live viewfinder locally to help with framing, plus connection status. It never receives Item metadata, titles, or other archive data; a capture request contains only an opaque capture ID.
- **Capture method:** Use `ImageCapture.takePhoto()` at the camera's maximum photo resolution, which gives full sensor resolution on supporting Chrome builds. If that fails, try `takePhoto()` without options. As a last resort, grab a video frame to a canvas and encode it as PNG, avoiding lossy recompression. Record which method was used, and the actual pixel dimensions, so the operator can see a lower-quality fallback.
- **One capture at a time:** A session can have only one outstanding capture request. An Item can have only one received capture waiting for review. **Take photo** is unavailable until the current capture is accepted, retaken, or discarded.
- **Unconfirmed captures:** Store these in a separate `Capture` model and staging subdirectory, not as Photos. They persist until the operator accepts or discards them, even if the session ends or the page reloads. Accepting one turns it into a Photo through `stage_photo`, which appends it in order, then uploads it.
- **Access:** Following Phase 0, there are no logins. The QR code's join URL contains an unguessable token. Only the operator can approve the phone. Afterwards the phone authenticates every request with a separate phone token issued at join.

### 1. Phone secure context (Chrome flag)

- [x] Document in the README how to run the app for the phone: `python manage.py runserver 0.0.0.0:8000`, adding the laptop's LAN IP to `DJANGO_ALLOWED_HOSTS`, and opening the laptop browser at `http://<laptop-ip>:8000`, not `localhost`, so the QR code contains an address the phone can reach.
- [ ] **[User]** On the laptop, find its LAN IP, add it to `DJANGO_ALLOWED_HOSTS` (and optionally set `HEIRLOOM_PHONE_BASE_URL`), open the firewall port if needed, start the server as documented, and open the app at the LAN address. Repeat the address steps at each new location.
- [x] Add an optional `HEIRLOOM_PHONE_BASE_URL` environment variable, for example `http://192.168.1.20:8000`, used to build the join URL. If unset, build it from the laptop request. If that host is `localhost`, `127.0.0.1`, or `::1`, show a warning beside the QR code explaining both fixes. Validate the variable as an `http` or `https` URL with no path, and document it with the other variables.
- [x] Document phone setup in the README for non-technical users:
  1. Find the laptop's IP with `hostname -I`. If `ufw` is active, allow the port with `sudo ufw allow 8000/tcp`.
  2. On the phone, open Chrome and go to `chrome://flags/#unsafely-treat-insecure-origin-as-secure`.
  3. Enter the origin, for example `http://192.168.1.20:8000`. Several origins may be entered separated by commas, so the home and sister's-house addresses can both be listed.
  4. Set the flag to **Enabled** and tap **Relaunch**.
  5. Repeat when the laptop's address changes. A DHCP reservation on the router keeps it stable.
  6. Phone and laptop must be on the same Wi-Fi network, and not a guest network with client isolation.
- [ ] **[User]** Following the README, enable the Chrome flag on each phone for the laptop's origin(s), and confirm the phone page no longer shows the insecure-context message.
- [x] On the phone page, check `window.isSecureContext`. If false, show the exact `location.origin` to enter in the flag, with the steps above, instead of trying the camera.
- [x] **Documented fallback only (do not implement):** Add a README section marked "Fallback, not implemented or tested" describing a local certificate:
  - install `mkcert` and `libnss3-tools`, run `mkcert -install`, and run `mkcert <laptop-ip> localhost 127.0.0.1`;
  - run Caddy with a Caddyfile like `https://<laptop-ip>:8443 { tls <cert>.pem <key>.pem; reverse_proxy 127.0.0.1:8000 }`;
  - copy `$(mkcert -CAROOT)/rootCA.pem` to each phone and install it under **Settings → Security & privacy → More security settings → Encryption & credentials → Install a certificate → CA certificate**;
  - note the Django settings this would need: `CSRF_TRUSTED_ORIGINS`, `SECURE_PROXY_SSL_HEADER`, and `HEIRLOOM_PHONE_BASE_URL` with `https`.

### 2. Dependencies and models

- [x] Add `segno` (pure Python, no dependencies; 1.6.6 when this was written), pinned, to generate the QR code as inline SVG. Vendor no new JavaScript libraries.
- [x] Add these models and generate a migration:

| Model | Fields |
|---|---|
| **CaptureSession** | `join_token` (unique, `secrets.token_urlsafe(32)`), `phone_token` (blank until a phone joins; compare with `secrets.compare_digest`), `status` (`TextChoices`: `waiting`, `join_requested`, `connected`, `denied`, `disconnected`, `ended`), `phone_user_agent` (shown to the operator when approving), `phone_last_seen` (nullable), `camera_error` (blank), `camera_info` (`JSONField`: camera label and photo capabilities reported by the phone), `created_at`, and `ended_at` (nullable). |
| **Capture** | `id` (`UUIDField` primary key), `session` (FK, `PROTECT`), `item` (FK, `PROTECT`), `status` (`TextChoices`: `requested`, `taking`, `received`, `failed`, `accepted`, `discarded`), `file` (`FileField` using Phase 2's `staging_storage`, named `captures/<id><ext>`, blank), `content_type`, `size`, `width`, `height`, `method` (`image_capture`, `image_capture_default`, or `video_frame`), `error`, `photo` (nullable `OneToOneField` to Photo, set on accept), `requested_at`, and `received_at` (nullable). |

- [x] Add a partial `UniqueConstraint` allowing at most one Capture per session with status `requested` or `taking`, and another allowing at most one Capture per Item with status `received`.
- [x] Ensure only one CaptureSession is ever in `waiting`, `join_requested`, or `connected`. Do this in a transaction when starting a session, with a partial unique constraint if practical.
- [x] Put state transitions in a service module such as `archive/capture.py`. Each transition is a conditional queryset update, as in Phase 2, so concurrent requests cannot apply conflicting changes. A `refresh_session(session)` helper, called on every poll, applies timeouts and persists the results:
  - `waiting` for more than 15 minutes becomes `ended` (expired);
  - `connected` with `phone_last_seen` older than 15 seconds becomes `disconnected`;
  - a `requested` capture older than 30 seconds, or a `taking` capture older than 180 seconds (allowing slow Wi-Fi uploads of large files), becomes `failed` with a clear message.
- [x] A `disconnected`, `denied`, or `ended` session is final; per Phase 0, never reconnect it automatically.
- [x] Use module-level constants for timeouts and patch `django.utils.timezone.now` in tests. No new test dependency is needed.

### 3. Laptop endpoints and Item page

All laptop endpoints return JSON except the QR code and image file endpoints. They use the `base.js` fetch helper, with URLs passed in `data-` attributes.

- [x] **Session endpoints:**
  - `POST /capture/session/start/` ends any active session and creates a new `waiting` session.
  - `GET /capture/session/?item=<pk>` returns the session state: status, phone user agent, last seen, camera error and info, and the join URL. For the given Item it also returns its outstanding or received capture, if any.
  - `POST /capture/session/<pk>/approve/`, `/deny/`, and `/end/` change the session's state.
  - `GET /capture/session/<pk>/qr.svg` returns the join URL as an SVG QR code.
- [x] **Capture endpoints:**
  - `POST /items/<pk>/captures/` (**Take photo**) creates a `requested` capture. It returns 409 with a clear message if the session isn't connected, a capture is outstanding, or the Item has an unreviewed capture.
  - `GET /captures/<id>/file/` serves the received image for review.
  - `POST /captures/<id>/accept/`, with an optional photo title, runs in a transaction. Phase 2's `stage_photo(item, uploaded_file, title="")` reads `uploaded_file.name`, `.content_type` and `.chunks()`. Pass it a `django.core.files.File` opened on the capture file, with `name` set to a descriptive filename and a `content_type` attribute set from the capture. It copies the file into staging, computes the checksum, and appends the Photo in order. Then set the capture's `photo` and status `accepted`, and delete the capture file after commit. It is idempotent: a repeated accept returns the same Photo. Upload then happens through the existing `photo_upload` endpoint, `POST /photos/<pk>/upload/`.
  - `POST /captures/<id>/retake/` atomically discards the received capture, deletes its file, and creates a new `requested` capture.
  - `POST /captures/<id>/rotate/` with `direction` `clockwise` or `anticlockwise` turns a received capture a quarter turn without loss: JPEGs only change their EXIF orientation, and PNG frames are rotated in pixels. It swaps the stored width and height and returns 409 if the capture is no longer awaiting review. `file_url` carries a version so the review image reloads.
  - `POST /captures/<id>/discard/` discards without retaking.
  - *(Later added.)* Each capture records its net `rotation` in quarter turns clockwise. When a new item capture arrives, the rotation of the most recently received item capture is applied to it before it is marked received; a file that cannot be rotated is kept as sent.
  - *(Later added.)* `POST /capture/session/<pk>/lock/` with `locked` `true` or `false` sets `camera_lock` and increments `camera_lock_request`. `GET /phone/poll/` returns both. When the request number changes, the phone switches `exposureMode` and `whiteBalanceMode` to `continuous`, waits for them to settle, and, when locking, switches them to `manual`. It then reports the result as `camera_lock` to `POST /phone/status/`, stored in `camera_lock_status`.
  - *(Later added.)* `POST /capture/test/` requests a test photo: a capture with no Item, shown only on the Connect phone page and never accepted. A new test photo or a new session discards the previous one.
- [x] **Item page photo section (view mode only):** Capture needs a saved, valid Item, so hide capture controls in create and edit modes. Show:
  - **Phone panel:** a status badge for each state; **Connect phone** or **Start new session**; the QR code, with the join URL as text and the localhost warning when relevant; join-request details with **Allow** and **Deny**; and the last seen time and any camera error.
  - **Take photo** button: enabled only when connected with nothing outstanding. While a capture is in progress, show "Waiting for phone…".
  - **Review panel** for a received capture: the image (click to zoom to full size at that point), file size, and capture method (with a warning for `video_frame`), an optional title field, rotate buttons, and **Upload**, **Retake**, and **Discard** buttons.
  - The Phase 2 photo list, in order with upload status. Accepted captures appear as pending and upload automatically through the Phase 2 upload endpoint while the operator continues.
- [x] Poll session state every second while a session is active or a capture is outstanding. Rebuild the whole panel from server state on every response, so a page refresh restores everything. Disable buttons while their request is in flight to prevent double submission. Report failures through the shared toast.

### 4. Phone endpoints and page

- [x] **Join flow:**
  - `GET /phone/<join_token>/` serves a standalone, mobile-first page. It extends `base_page.html` without the navbar and shows no archive data. An unknown or finished token shows "This session has ended; ask the operator to start a new one."
  - `POST /phone/<join_token>/join/` moves a `waiting` session to `join_requested`, stores the user agent, and returns a newly generated phone token. If a phone has already joined, it returns 409 ("This session already has a phone").
  - The page keeps the phone token in `sessionStorage` and sends it in an `X-Phone-Token` header on all later requests. A missing or wrong token gets 403.
- [x] **Other endpoints**, all requiring the phone token:
  - `GET /phone/poll/` updates `phone_last_seen` and returns `{state, capture_id}`. Phase 0 has no reconnection, so it returns 410 once the session is final.
  - `POST /phone/status/` reports camera info or a camera error.
  - `POST /phone/captures/<id>/start/` moves a capture from `requested` to `taking`.
  - `POST /phone/captures/<id>/upload/` accepts a multipart image plus `width`, `height`, and `method`. It streams the file to `captures/<id><ext>` under `HEIRLOOM_STAGING_DIR` with `fsync` and an atomic rename, then marks the capture `received`. It is idempotent if already received. It rejects captures from other sessions or in the wrong state, and accepts `image/*` only, with no size limit.
  - `POST /phone/captures/<id>/error/` marks the capture `failed` with the phone's message.
- [x] **Phone page behaviour:**
  1. Show "Waiting for approval…" while polling.
  2. Once connected, call `getUserMedia({audio: false, video: {facingMode: {ideal: "environment"}, width: {ideal: 4096}, height: {ideal: 3072}}})`, show the viewfinder full-screen, and report the camera label and `getPhotoCapabilities()` through `/phone/status/`.
  3. Map `NotAllowedError`, `NotFoundError`, and `NotReadableError` to plain-language messages, such as how to allow the camera in Chrome's site settings. Show them on the phone and report them to the laptop.
  4. Request a screen wake lock with `navigator.wakeLock.request("screen")` and re-request it on `visibilitychange`. If unsupported, show advice to lengthen the screen timeout.
  5. When a poll returns a `capture_id`: call start, take the photo using the method order in **Design decisions**, read the dimensions with `createImageBitmap(blob)`, and upload. Show "Sending…" and a brief "Sent" confirmation. Retry the upload up to 3 times on network errors before reporting an error.
  6. On a 410, stop the camera and polling, and show the "session ended / disconnected" message.

### 5. Verification

- [x] Add Django tests for:
  - session start ending the previous session, and the one-active-session rule;
  - join, a second phone rejected, approve and deny;
  - phone token enforcement;
  - each timeout transition, with patched time, and finality of disconnected sessions;
  - Take photo conflicts (409);
  - phone upload state checks, idempotency, and cross-session rejection;
  - retake replacing only the unconfirmed capture;
  - accept creating a correctly ordered Photo, moving the file, deleting the capture file, and being idempotent;
  - discard;
  - unreviewed captures surviving a session end;
  - QR SVG and join URL building, including the localhost warning and `HEIRLOOM_PHONE_BASE_URL`;
  - phone responses containing no Item data.
- [ ] **[User]** Do a manual device check on the laptop and the Pixel 10 (and another Android phone when available). Record the results, including the actual photo resolution and capture method, in the README, or give them to an agent to write up. Report problems for an agent to fix:
  - flag setup and the insecure-context message;
  - denied, then allowed, pairing;
  - camera permission denial;
  - screen lock and Wi-Fi drop leading to disconnect and a new session;
  - laptop page refresh mid-capture;
  - double-clicking **Take photo** and **Upload**;
  - retakes;
  - a 5-page document in order;
  - a failed Drive upload then retry;
  - legibility of small handwriting in the Drive original.
- [x] Run `manage.py check`, the targeted tests, and the Black pre-commit hook.

**Exit:** An operator can connect the phone once, catalogue and photograph an item from the laptop, and reliably see whether every photo was saved.

## Phase 4: Browse, refine, and deploy

Implement the steps below in order, skipping **[User]** tasks. Phases 1 to 3 already delivered:

- search, filters, pagination, and person and alias lookup;
- Item and Person editing;
- Drive setup, phone setup, and LAN running instructions in the README.

This phase covers what remains: protecting the metadata, an easy and safe start and stop, an app-wide view of problems, and plain-language documentation for the household.

- [x] Complete the agreed browsing, filtering, search, person/alias lookup, and text editing workflows (done in Phase 1).
- [x] Document running on the LAN, Drive configuration, and the phone's secure context (done in Phases 2 and 3 in the README).

### 1. Database backup to Drive

- [x] Extend `DriveClient` in `archive/drive.py`:
  - add an optional `app_properties` argument to `create_folder`;
  - add `find_files(parent_id, app_properties)` using `files().list` with `q` built from `'<parent>' in parents and trashed = false` plus one `appProperties has { key='…' and value='…' }` clause per property, and `fields="files(id,name,md5Checksum,size)"`. With the `drive.file` scope, this only sees files the app created. Quote IDs and values safely.
- [x] Update `FakeDriveClient` in the tests to match.
- [x] Add `python manage.py backup_database`:
  1. Write a consistent copy with Python's `sqlite3` `Connection.backup()` (not a file copy, which can catch a half-written database) to `backups/heirloom-db-YYYYMMDD-HHMMSS.sqlite3` under `HEIRLOOM_STAGING_DIR`.
  2. Find the `Backups` folder inside `GOOGLE_DRIVE_FOLDER_ID` by `appProperties` `{"heirloom_role": "db_backups"}`, creating it with those properties if missing.
  3. Upload with `{"heirloom_role": "db_backup"}` and verify the MD5 and size, as Phase 2 does for photos.
  4. On success, delete the local copy and print the Drive file name and link. On failure, keep the local copy, print its path and a plain-language error, and exit non-zero.
  5. Never delete or prune backups in Drive.
  6. Accept `--local-only` to just write the local copy, for use without Drive configuration.
- [x] Add tests with the fake client: a successful upload deletes the local copy; a failure keeps it and exits non-zero; the Backups folder is reused rather than recreated; and the copy opens as a valid SQLite database containing existing rows.

### 2. Start script and safe settings

- [x] Running with `DJANGO_DEBUG=true` on the LAN shows detailed error pages, including settings and data, to any device on the network. With debug off, `runserver` stops serving static files. Use `python manage.py runserver --insecure 0.0.0.0:8000` with `DJANGO_DEBUG=false`. `--insecure` only makes the development server serve static files, which is acceptable on the trusted LAN. Confirm `django.contrib.staticfiles` is installed and add a test that a vendored asset is served in this mode, if practical.
- [x] Add an executable `scripts/heirloom-start.sh` (Bash, `set -euo pipefail`). The project convention is to activate the virtual environment with `source .venv/bin/activate`, and the user exports the app's environment variables in that `activate` file. The script must:
  1. Run from the repository root regardless of the caller's directory.
  2. `source .venv/bin/activate`. If it is missing, explain how to create the virtual environment and exit.
  3. If `DJANGO_SECRET_KEY` is still unset, explain that the variables belong in `.venv/bin/activate`, link to the README, and exit.
  4. Use plain `python` from the activated environment, not `.venv/bin/python`.
  5. Force `DJANGO_DEBUG=false` for this run.
  6. Print the laptop's LAN addresses from `hostname -I` as `http://<ip>:8000` and warn about any address missing from `DJANGO_ALLOWED_HOSTS`.
  7. If `python manage.py migrate --check` reports unapplied migrations, run `backup_database --local-only` and then `migrate`.
  8. Start `python manage.py runserver --insecure 0.0.0.0:8000` in the foreground.
  9. When it exits, including on Ctrl+C (use a `trap`), run `upload_pending` and then `backup_database`, and print whether each succeeded. Do not use `exec`, so the trap still runs.
- [x] In the README, document adding the `export` lines for every variable to the end of `.venv/bin/activate`, with placeholder values only. `.venv` is Git-ignored, so the secrets stay out of the repository. Note that recreating the virtual environment replaces `activate`, so the lines must be re-added; keep a private copy. Optionally, add matching `unset` lines inside the `deactivate` function. Do not add a separate env file or example env file.
- [x] Check the script with `bash -n` and, if available, `shellcheck`.

### 3. Problems at a glance

- [x] On the home Item list, add a photo count column and a warning icon (Bootstrap Icons) when the Item has photos that are not uploaded or an unreviewed capture. Use queryset annotations, not per-row queries.
- [x] Add a **Needs attention** page (`GET /attention/`) listing, grouped by Item with links:
  - photos that are pending, failed (with the error), or stale while uploading;
  - captures received but not reviewed.

  It also has a **Retry all uploads** button that calls the existing upload endpoint one photo at a time and updates each row.
- [x] Add a navbar link with a count badge, provided by a small context processor that makes two cheap count queries. Hide the badge when the count is zero.
- [x] Add tests for the annotations, the page contents, and the context processor count.

### 4. Plain-language documentation

- [x] Write `docs/operator-guide.md` for non-technical household members and link it from the top of the README. Use short numbered steps and no jargon. Sections:
  1. **One-time setup:** laptop and Google setup, pointing to the README; adding the variables to `.venv/bin/activate`; and the phone Chrome flag.
  2. **Starting the app:** run `scripts/heirloom-start.sh` and open the printed address.
  3. **Adding an item and its people.**
  4. **Connecting the phone and photographing pages:** Allow or Deny, then Take photo, Upload, Retake, or Discard, keeping pages in order.
  5. **Checking that everything uploaded:** status badges and the Needs attention page.
  6. **Stopping the app:** Ctrl+C, after which the automatic upload and backup run; check that it reports success.
  7. **At a new location:** new IP address, allowed hosts, and the phone flag.
  8. **Who can see what:** anyone on the Wi-Fi can open the app; never run it on public or guest Wi-Fi; Drive sharing is managed in Drive.
  9. **Restoring from a backup:** stop the app, download the latest file from Drive's `Backups` folder, replace the file at `HEIRLOOM_DATABASE_PATH` (default `db.sqlite3`) after keeping the old one, run `migrate`, and start again.
- [x] Include a troubleshooting table, symptom then fix, covering:
  - the phone can't open the page (same Wi-Fi, firewall, allowed hosts, IP changed);
  - the phone says "treat as secure" (the flag);
  - camera blocked (Chrome site permission);
  - the phone shows "disconnected" (start a new session; keep the screen on);
  - an upload failed (Retry, Needs attention, `upload_pending`);
  - a Google sign-in error (the Drive owner re-runs `drive_authorize --folder-id <existing id>`);
  - the page looks unstyled (use the start script, which serves static files);
  - "database is locked" (wait, then retry).

### 5. Verification and rehearsal

- [x] Run `manage.py check`, the targeted tests, and the Black pre-commit hook.
- [ ] **[User]** Add the environment variable exports to `.venv/bin/activate` (and keep a private copy), start the app with the script, stop it with Ctrl+C, and confirm a backup appears in Drive's `Backups` folder.
- [ ] **[User]** Using the dev profile, follow the guide's restore steps once with a downloaded backup and confirm the data is intact.
- [ ] **[User]** Run an end-to-end rehearsal on the target network with representative non-sensitive documents, following only `docs/operator-guide.md`. Verify photo legibility, ordering, metadata, Drive access, upload retry, and the Needs attention page. Note anything confusing in the guide, and report issues for an agent to fix.
- [ ] Address usability or reliability issues and guide corrections from the rehearsal before digitising irreplaceable material.

**Exit:** Using only the operator guide, the household can start the app, capture and retrieve a document, retry a failed upload, and stop the app with a verified database backup in Drive.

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
