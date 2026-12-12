#!/usr/bin/env bash
# Point the Cloud Run service at the Cloud SQL PostgreSQL database.
# The password is typed hidden, URL-encoded here, and never printed or saved to the repo.
# Usage (in Google Cloud Shell): bash scripts/set_database_url.sh
set -euo pipefail

PROJECT="${PROJECT:-project-328821a7-d387-4e47-95a}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-skill-up}"
INSTANCE="${INSTANCE:-skillup-db}"
DB_NAME="${DB_NAME:-skillup}"
DB_USER="${DB_USER:-skillup}"
CONN="$PROJECT:$REGION:$INSTANCE"

read -rsp "Password for database user $DB_USER (hidden): " DBPASS
echo
if [ -z "$DBPASS" ]; then
  echo "No password entered. Nothing was changed."
  exit 1
fi

ENCODED=$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.stdin.read().rstrip("\n"), safe=""))' <<<"$DBPASS")
URL="postgresql://${DB_USER}:${ENCODED}@/${DB_NAME}?host=/cloudsql/${CONN}"
unset DBPASS ENCODED

# Attach the instance (Unix socket at /cloudsql) and set DATABASE_URL. Other variables are kept.
gcloud run services update "$SERVICE" --project "$PROJECT" --region "$REGION" --quiet \
  --add-cloudsql-instances "$CONN" \
  --update-env-vars "DATABASE_URL=${URL}" >/dev/null
unset URL

echo "Saved. Cloud Run is rolling out a revision that stores data in Cloud SQL."
echo "Check: sign up once, redeploy or wait for a restart, then sign in again. The account should still exist."
