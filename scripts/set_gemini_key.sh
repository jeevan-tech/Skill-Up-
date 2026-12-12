#!/usr/bin/env bash
# Store the Gemini API key on the Cloud Run service.
# The key is typed hidden, never written to disk or the repo, and never printed.
# Usage (in Google Cloud Shell): bash scripts/set_gemini_key.sh
set -euo pipefail

PROJECT="${PROJECT:-project-328821a7-d387-4e47-95a}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-skill-up}"

read -rsp "Paste your Gemini API key (input is hidden): " KEY
echo
if [ -z "${KEY// /}" ]; then
  echo "No key entered. Nothing was changed."
  exit 1
fi

# --update-env-vars only changes the three variables below and keeps the rest (for example APEXHIRE_DB).
gcloud run services update "$SERVICE" \
  --project "$PROJECT" --region "$REGION" --quiet \
  --update-env-vars "AI_PROVIDER=gemini,GEMINI_MODEL=gemini-2.5-flash,GEMINI_API_KEY=${KEY}" >/dev/null

unset KEY
echo "Saved. Cloud Run is rolling out a new revision with the key."
echo "Next: open https://aistudio.google.com/api-keys and delete any key that was pasted in chat."
