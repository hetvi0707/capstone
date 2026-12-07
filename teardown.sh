#!/usr/bin/env bash
# Remove everything deploy.sh created. To delete the whole project instead:
#   gcloud projects delete "$PROJECT_ID"
set -uo pipefail
: "${PROJECT_ID:?Export PROJECT_ID first}"
REGION="${REGION:-us-central1}"
gcp() { gcloud --project "$PROJECT_ID" --quiet "$@"; }

for role in coordinator jobs advising it jobs-tool calendar-tool ticket-tool; do
  gcp run services delete "campus-$role" --region "$REGION"
done
gcp artifacts repositories delete campus-capstone --location "$REGION"
gcp storage rm --recursive "gs://$PROJECT_ID-campus-build-source"
gcp firestore databases delete --database='(default)'
for role in coordinator jobs advising it jobs-tool calendar-tool ticket-tool build; do
  gcp iam service-accounts delete "campus-$role@$PROJECT_ID.iam.gserviceaccount.com"
done
echo "Teardown finished for $PROJECT_ID."
