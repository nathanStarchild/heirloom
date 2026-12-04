#!/usr/bin/env bash
# Start Heirloom on the local network, then upload photos and back up the
# database when it stops. See docs/operator-guide.md.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

PORT=8000

if [[ ! -f .venv/bin/activate ]]; then
    echo "The virtual environment is missing. Create it from the repository root with:"
    echo "  python3 -m venv .venv"
    echo "  source .venv/bin/activate"
    echo "  python -m pip install -r requirements-dev.txt"
    echo "Then add your settings to the end of .venv/bin/activate (see README.md)."
    exit 1
fi
# shellcheck disable=SC1091
source .venv/bin/activate

if [[ -z "${DJANGO_SECRET_KEY:-}" ]]; then
    echo "DJANGO_SECRET_KEY is not set."
    echo "Add the export lines for every setting to the end of .venv/bin/activate."
    echo "See the 'Starting the app from a script' section of README.md."
    exit 1
fi

# Debug pages would show settings and data to every device on the network.
export DJANGO_DEBUG=false

echo "Heirloom will be available at:"
read -r -a addresses <<<"$(hostname -I 2>/dev/null || true)"
for address in "${addresses[@]}"; do
    echo "  http://${address}:${PORT}"
    if [[ ",${DJANGO_ALLOWED_HOSTS:-}," != *",${address},"* ]]; then
        echo "  WARNING: ${address} is not in DJANGO_ALLOWED_HOSTS, so this address will be refused."
    fi
done
if [[ ${#addresses[@]} -eq 0 ]]; then
    echo "  (no network address found; is the laptop connected to Wi-Fi?)"
fi

if ! python manage.py migrate --check >/dev/null 2>&1; then
    echo "The database needs updating. Saving a copy first..."
    python manage.py backup_database --local-only
    python manage.py migrate
fi

finished=false
started=false
finish() {
    # A second Ctrl+C must not interrupt the upload or backup.
    trap '' INT TERM
    if [[ ${finished} == true || ${started} == false ]]; then
        return
    fi
    finished=true
    echo
    echo "Heirloom has stopped. Uploading any waiting photos..."
    if python manage.py upload_pending; then
        echo "Photo upload: OK"
    else
        echo "Photo upload: FAILED. Run this script again, or run: python manage.py upload_pending"
    fi
    echo "Backing up the database to Google Drive..."
    if python manage.py backup_database; then
        echo "Database backup: OK"
    else
        echo "Database backup: FAILED. A local copy was kept under the staging folder."
    fi
}
trap finish EXIT
trap 'exit 130' INT TERM

started=true
# Not exec, so the trap above still runs when the server stops.
python manage.py runserver --insecure "0.0.0.0:${PORT}" || true
