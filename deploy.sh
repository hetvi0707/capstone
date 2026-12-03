#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${PROJECT_ID:?Export PROJECT_ID with your class GCP project ID}"
REGION="${REGION:-us-central1}"
GEMINI_MODEL="${GEMINI_MODEL:-gemini-3.5-flash-lite}"
MODEL_LOCATION="${MODEL_LOCATION:-global}"
REPO=campus-capstone
SOURCE_BUCKET="gs://$PROJECT_ID-campus-build-source"
IMAGE="${CAPSTONE_IMAGE:-$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/campus:$(date -u +%Y%m%d%H%M%S)}"
gcp() { gcloud --project "$PROJECT_ID" --quiet "$@"; }
account() { echo "campus-$1@$PROJECT_ID.iam.gserviceaccount.com"; }
project_role() {
  local output delay
  for delay in 1 2 4 8 16 0; do
    if output=$(gcp projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$(account "$1")" --role="$2" --condition=None 2>&1); then
      return 0
    fi
    if [[ "$output" != *"Service account "*"does not exist."* || "$delay" == 0 ]]; then
      break
    fi
    sleep "$delay"
  done
  printf '%s\n' "$output" >&2
  return 1
}
ensure_account() {
  if ! gcp iam service-accounts describe "$(account "$1")" >/dev/null 2>&1; then
    gcp iam service-accounts create "campus-$1"
  fi
}
service_url() {
  gcp run services describe "campus-$1" --region "$REGION" --format='value(status.url)'
}
invoke() {
  gcp run services add-iam-policy-binding "campus-$1" --region "$REGION" \
    --member="serviceAccount:$(account "$2")" --role=roles/run.invoker >/dev/null
}
deploy() {
  local role="$1" extra="${2:-}"
  local variables="MODE=cloud,ROLE=$role,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GOOGLE_CLOUD_LOCATION=$MODEL_LOCATION"
  variables+=",GOOGLE_GENAI_USE_VERTEXAI=TRUE,GEMINI_MODEL=$GEMINI_MODEL,ENABLE_FAILURE_DRILLS=1,CAPTURE_MESSAGES=1"
  gcp run deploy "campus-$role" --image "$IMAGE" --region "$REGION" \
    --service-account "$(account "$role")" --no-allow-unauthenticated \
    --memory 1Gi --timeout 120 --min-instances 0 --max-instances 3 \
    --set-env-vars "${variables}${extra:+,$extra}"
}

gcp services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  aiplatform.googleapis.com firestore.googleapis.com cloudtrace.googleapis.com logging.googleapis.com
if ! gcp artifacts repositories describe "$REPO" --location "$REGION" >/dev/null 2>&1; then
  gcp artifacts repositories create "$REPO" --location "$REGION" --repository-format docker
fi
if ! gcp firestore databases describe --database='(default)' >/dev/null 2>&1; then
  gcp firestore databases create --database='(default)' --location="$REGION" --type=firestore-native
fi
for role in coordinator jobs advising it jobs-tool calendar-tool ticket-tool; do
  ensure_account "$role"
  project_role "$role" roles/cloudtrace.agent
done
for role in coordinator jobs advising it; do
  project_role "$role" roles/aiplatform.user
done
project_role ticket-tool roles/datastore.user
if [[ -z "${CAPSTONE_IMAGE:-}" ]]; then
  if ! gcp storage buckets describe "$SOURCE_BUCKET" >/dev/null 2>&1; then
    gcp storage buckets create "$SOURCE_BUCKET" --location="$REGION" --uniform-bucket-level-access
  fi
  ensure_account build
  project_role build roles/logging.logWriter
  gcp storage buckets add-iam-policy-binding "$SOURCE_BUCKET" \
    --member="serviceAccount:$(account build)" --role=roles/storage.objectViewer >/dev/null
  gcp artifacts repositories add-iam-policy-binding "$REPO" --location="$REGION" \
    --member="serviceAccount:$(account build)" --role=roles/artifactregistry.writer >/dev/null
  gcp builds submit --config cloudbuild.yaml --region "$REGION" \
    --service-account="projects/$PROJECT_ID/serviceAccounts/$(account build)" \
    --gcs-source-staging-dir="$SOURCE_BUCKET/source" --substitutions="_IMAGE=$IMAGE" --suppress-logs .
fi
for role in jobs-tool calendar-tool ticket-tool; do deploy "$role"; done
deploy jobs "JOBS_TOOL_URL=$(service_url jobs-tool)"
deploy advising "CALENDAR_TOOL_URL=$(service_url calendar-tool)"
deploy it "TICKET_TOOL_URL=$(service_url ticket-tool)"
for role in jobs advising it; do
  gcp run services update "campus-$role" --region "$REGION" --update-env-vars "SERVICE_URL=$(service_url "$role")"
done
invoke jobs-tool jobs
invoke calendar-tool advising
invoke ticket-tool it
deploy coordinator "JOBS_URL=$(service_url jobs),ADVISING_URL=$(service_url advising),IT_URL=$(service_url it)"
for role in jobs advising it; do invoke "$role" coordinator; done
echo "Private coordinator URL: $(service_url coordinator)"
