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

## Environment configuration

Phase 1, Step 2 will configure the application to require these environment
variables. Generate a local secret key with
`python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'`;
do not commit it.

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required Django secret key. |
| `DJANGO_DEBUG` | Explicit local debug setting (`true` or `false`). |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames or IP addresses, including the laptop's LAN address when needed. |

No environment file is assumed or committed. Do not expose the development
server beyond the trusted local network.
