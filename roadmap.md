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

### Photography workflow

- [x] **Devices:** Target Android phones and Chrome, starting with a Pixel 10 and testing another Android phone when available. Use broadly supported browser capabilities rather than relying on features exclusive to recent phones. Prefer the rear camera; check camera permission, screen locking, and session reliability on actual devices and address compatibility issues as they arise.
- [x] **Capture workflow:** Enter and save a valid Item before adding photos; show validation errors for correction before capture. Optional metadata may remain blank, but the Item must meet all required validation, including having at least one person. On the laptop, trigger a photo, review the captured still, and choose to upload it or retake it. Repeat for subsequent pages or sides, preserving their order. A retake replaces the unconfirmed capture, not an already uploaded photo. The saved Item can exist before its first photo.
- [x] **Live preview:** Not required initially. Show the captured still for the laptop operator to review before deciding whether to upload or retake.
- [x] **Camera controls:** Start with automatic focus and exposure, the rear camera, and the highest practical supported capture resolution. Do not depend on device-specific manual controls in the initial workflow; add controls later if real-world use shows they are needed. Report camera or capture failures clearly.
- [x] **Joining and disconnection:** The laptop starts a session and displays a QR code for the phone to scan. The laptop operator must allow or deny the phone's join request; allow only one phone per session. If the phone disconnects, start a new session from the laptop rather than attempting automatic reconnection. Make the connected/disconnected and approval states clear.
- [x] **Photo quality:** Capture the best quality available through the supported phone/browser combination, preserving the original capture rather than downscaling or recompressing it for storage. Do not impose an application-level file-size limit; account for practical browser, network, host, and Drive limits and report failures explicitly. Confirm actual resolution and legibility on target devices.

### Google Drive and data safety

- [x] **Drive folder and access:** The user's sister will create the Google Drive folder and share it with the account used by the app. Integrate with that folder through a suitable Django storage backend or Drive API approach; confirm the specific account and setup during implementation. The family will manage protection and sharing of the Drive folder.
- [x] **Credentials:** Supply tokens, API keys, and other application credentials via environment variables, not the repository. Determine the minimum Google authorization setup needed for the chosen integration during implementation. Handling exceptional cases such as revoked access is not a project priority.
- [x] **Failed uploads:** Stage captures locally until Drive confirms upload. Show pending, failed, and uploaded states, retain failed captures, and provide a way to retry; do not report an upload as successful before confirmation.
- [x] **Backups and restores:** Out of scope for now. Local staging supports upload recovery but is not a backup.

### Hosting and access

- [x] **Host:** Initially run on the user's Ubuntu laptop, reachable by devices on the LAN. Django's development server is acceptable if it meets the workflow's needs. Running on the sister's computer, Docker, and a Raspberry Pi are possibilities to revisit later, not initial requirements.
- [x] **Phone camera access:** Solve the mobile browser's secure-context requirement as part of implementation. Investigate a locally trusted HTTPS certificate and an HTTPS-capable development server or local proxy; verify the chosen approach on Android Chrome and the target LAN. A certificate warning bypass alone may not establish a trusted secure context. Consider other approaches only if they work reliably on the target devices; do not assume ordinary LAN HTTP permits camera access.
- [x] **Access:** No app logins are required initially; any device on the trusted LAN may access the app. A phone still requires laptop approval to join a photography session. Do not expose the app directly to the internet; logins can be added later if needed.

## Development and style

- Use Python, Django, SQLite, Django templates, and vanilla JavaScript. jQuery and Bootstrap are familiar options, but neither is required from the start; decide whether they add value when the interface needs them. Avoid adding a frontend framework without a concrete reason.
- Format Python with Black and enforce it with a pre-commit hook. Keep configuration and dependency versions reproducible, and document the commands for contributors.
- Use clear, straightforward code, Django's built-in forms and validation where appropriate, and tests for behavior. Keep secrets in environment variables and out of source control.
- Do not use Django admin. Build the archive interface as ordinary application views and templates; no user login is required.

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

- [ ] Build ordinary Django forms, views, URLs, and templates to create, edit, list, and view Items and People, including managing individual aliases. Provide a way to create or select DocumentTypes and Languages without Django admin.
- [ ] Save an Item only after its required data and people selection validate; show useful errors and preserve submitted input. A valid Item may be saved before it has photos.
- [ ] Provide initial search across Item metadata and text, people and aliases, languages, and document types. Include date-range filters for both document and associated dates: match items whose derived bounds overlap the requested range, excluding unknown dates. Display dates at their entered precision.
- [ ] Leave photo capture, file uploads, Drive access, and polished browsing enhancements to later phases.

### 5. Verification

- [ ] Add Django tests for model and form validation, person/alias and Item workflows, at-least-one-person enforcement on create and edit, photo ordering, search, and date-range overlap. Cover unknown, year-only, month-level, exact, leap-day, and invalid dates, plus updates to derived bounds.
- [ ] Run migrations on a fresh SQLite database, Django's system checks and targeted tests, and the Black pre-commit hook. Document the commands and any local setup required.

**Exit:** The project runs locally without Django admin; valid Items and People can be created, found, edited, and persisted, including aliases, partial dates, and the required people relationship.

## Phase 2: Drive storage and upload recovery

- [ ] Implement the selected authorization and storage integration with configuration appropriate to the chosen host.
- [ ] Stage captures durably, upload them to the designated Drive folder, and persist the resulting file references. Expose pending, successful, and failed states with actionable retry or recovery.
- [ ] Handle interrupted uploads and retries without silently losing captures or claiming success. Avoid creating duplicate files on retry where practical.
- [ ] Ensure original Drive files are not implicitly deleted and provide access to stored photos. Deletion workflows remain deferred; backups and restores are out of scope.
- [ ] Test with a real non-sensitive Drive folder, including a failed upload and retry.

**Exit:** A captured file is staged locally, reaches the intended Drive location, and remains associated with the right record; a failed upload can be retried.

## Phase 3: Laptop and phone capture session

- [ ] Build the laptop workflow to save a valid Item, start/end a session, approve or deny a QR-joined phone, see connection and upload status, review each captured still, and choose upload or retake before continuing to the next ordered photo.
- [ ] Build the phone joining and camera page, including permission requests, rear-camera selection, explicit connection state, and handling of disconnects or expired sessions. Start a new session after a disconnect.
- [ ] Implement high-quality remote capture and still review using a suitable transport, automatic camera settings, and the original capture. Live preview and manual camera controls are not required initially.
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

## Reference: skipped feasibility phase

The following is retained as historical reference only, not a phase or prerequisite in the workflow. Relevant checks can be performed during implementation.

- [ ] On the Ubuntu laptop and Android phone, establish a LAN address and a trusted secure context for the app, then prove that the phone can grant camera access. Check network isolation and firewall settings if connectivity fails.
- [ ] Prove that a laptop can approve a QR-joined phone and trigger a high-quality capture without touching the phone after connection. Check screen locking, disconnection and starting a new session, and the actual target browsers.
- [ ] Test rear-camera selection, automatic focus and exposure, captured-still review, and achievable resolution on those devices. Record limitations and choose a transport appropriate to the workflow; live streaming is not required.
- [ ] Prove the chosen Google Drive authorization and upload path to the shared folder, including local staging and a failed upload.
- [ ] Resolve any Phase 0 decisions affected by the results before building the full workflow.

**Exit:** A documented, workable capture, connection, and storage approach on the intended devices, or a revised scope agreed before continuing.
