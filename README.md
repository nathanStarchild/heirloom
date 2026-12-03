# Heirloom

A locally operated Django application for cataloguing family documents.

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

The project uses SQLite (`db.sqlite3`), which is created locally and ignored by
Git. Local media and staging files are stored under `media/` and `staging/`;
these are also ignored.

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

Google Drive settings are not needed yet; their variables will be documented
when the Drive integration is added.

Do not expose the development server beyond the trusted local network.
