#!/usr/bin/env bash
set -euo pipefail

# Deploy the public hub UI/API. Mutating endpoints still require MESH_HUB_TOKEN.
# Usage:
#   PROJECT_ID=my-project ./deploy/cloudrun.sh --preflight
#   PROJECT_ID=my-project ./deploy/cloudrun.sh --redeploy
#   PROJECT_ID=my-project MESH_HUB_TOKEN='long-random-value' ./deploy/cloudrun.sh

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-west1}"
FIRESTORE_LOCATION="${FIRESTORE_LOCATION:-us-west1}"
SERVICE="${SERVICE:-experimentmesh-hub}"
REPOSITORY="${REPOSITORY:-experimentmesh}"
SERVICE_ACCOUNT="${SERVICE_ACCOUNT:-experimentmesh-hub}"
TOKEN_SECRET="${TOKEN_SECRET:-experimentmesh-hub-token}"
GEMINI_SECRET="${GEMINI_SECRET:-experimentmesh-gemini-key}"
VAPID_SECRET="${VAPID_SECRET:-experimentmesh-vapid-private-key}"
MODE="${1:-deploy}"

fail() { echo "error: $*" >&2; exit 2; }
command -v gcloud >/dev/null || fail "gcloud is not installed"
command -v docker >/dev/null || fail "Docker is not installed"
[[ -n "$PROJECT_ID" && "$PROJECT_ID" != "(unset)" ]] || fail "set PROJECT_ID or run gcloud config set project"

echo "project=$PROJECT_ID region=$REGION service=$SERVICE"
gcloud auth print-access-token >/dev/null || fail "Google Cloud login expired; run: gcloud auth login"
gcloud projects describe "$PROJECT_ID" --format='value(projectId)' >/dev/null
gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)' >/dev/null

if [[ "$MODE" == "--preflight" ]]; then
  echo "preflight passed: authentication, project access, billing API, gcloud, and Docker are available"
  exit 0
fi

IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/hub:$(git rev-parse --short HEAD)"

if [[ "$MODE" == "--redeploy" ]]; then
  # The image is tagged with HEAD, so the files that go into it must be exactly HEAD's.
  if [[ -z "${MESH_ALLOW_DIRTY_DEPLOY:-}" ]] && \
     [[ -n "$(git status --porcelain -- pyproject.toml shared hub coordinator cli jobs deploy)" ]]; then
    fail "uncommitted changes in files that go into the image; commit them first (the tag is $(git rev-parse --short HEAD))"
  fi
  # Deliberately update only the container image. Omitting configuration flags makes
  # Cloud Run preserve the service account, environment, secrets and scaling policy.
  gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" >/dev/null
  gcloud artifacts repositories describe "$REPOSITORY" --project "$PROJECT_ID" \
    --location "$REGION" >/dev/null
  gcloud builds submit --project "$PROJECT_ID" --config deploy/cloudbuild.yaml \
    --substitutions="_IMAGE=$IMAGE" .
  gcloud run services update "$SERVICE" --project "$PROJECT_ID" --region "$REGION" \
    --image "$IMAGE" --quiet
  URL="$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" \
    --format='value(status.url)')"
  echo "redeployed: $URL"
  exit 0
fi

[[ "$MODE" == "deploy" ]] || fail "unknown argument $MODE (expected --preflight, --redeploy, or no argument)"
[[ -n "${MESH_HUB_TOKEN:-}" ]] || fail "set MESH_HUB_TOKEN to a long random value; it will be stored in Secret Manager"

gcloud services enable --project "$PROJECT_ID" \
  run.googleapis.com firestore.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com iam.googleapis.com

if ! gcloud firestore databases describe --project "$PROJECT_ID" --database='(default)' >/dev/null 2>&1; then
  gcloud firestore databases create --project "$PROJECT_ID" --database='(default)' \
    --location="$FIRESTORE_LOCATION" --type=firestore-native
fi

if ! gcloud artifacts repositories describe "$REPOSITORY" --project "$PROJECT_ID" \
  --location "$REGION" >/dev/null 2>&1; then
  gcloud artifacts repositories create "$REPOSITORY" --project "$PROJECT_ID" \
    --location "$REGION" --repository-format=docker --description="ExperimentMesh images"
fi

if ! gcloud iam service-accounts describe "$SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com" \
  --project "$PROJECT_ID" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$SERVICE_ACCOUNT" --project "$PROJECT_ID" \
    --display-name="ExperimentMesh Cloud Run hub"
fi
HUB_MEMBER="serviceAccount:$SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="$HUB_MEMBER" \
  --role=roles/datastore.user --condition=None >/dev/null

if ! gcloud secrets describe "$TOKEN_SECRET" --project "$PROJECT_ID" >/dev/null 2>&1; then
  printf '%s' "$MESH_HUB_TOKEN" | gcloud secrets create "$TOKEN_SECRET" --project "$PROJECT_ID" \
    --replication-policy=automatic --data-file=-
else
  printf '%s' "$MESH_HUB_TOKEN" | gcloud secrets versions add "$TOKEN_SECRET" --project "$PROJECT_ID" --data-file=-
fi
gcloud secrets add-iam-policy-binding "$TOKEN_SECRET" --project "$PROJECT_ID" --member="$HUB_MEMBER" \
  --role=roles/secretmanager.secretAccessor >/dev/null
SECRETS="MESH_HUB_TOKEN=$TOKEN_SECRET:latest"
ENV_VARS="MESH_LEDGER=firestore,MESH_GRAPH_CHECKPOINTER=firestore"

if [[ -n "${GEMINI_API_KEY:-}" ]]; then
  if ! gcloud secrets describe "$GEMINI_SECRET" --project "$PROJECT_ID" >/dev/null 2>&1; then
    printf '%s' "$GEMINI_API_KEY" | gcloud secrets create "$GEMINI_SECRET" --project "$PROJECT_ID" \
      --replication-policy=automatic --data-file=-
  else
    printf '%s' "$GEMINI_API_KEY" | gcloud secrets versions add "$GEMINI_SECRET" --project "$PROJECT_ID" --data-file=-
  fi
  gcloud secrets add-iam-policy-binding "$GEMINI_SECRET" --project "$PROJECT_ID" --member="$HUB_MEMBER" \
    --role=roles/secretmanager.secretAccessor >/dev/null
  SECRETS="$SECRETS,GEMINI_API_KEY=$GEMINI_SECRET:latest"
fi

if [[ -n "${MESH_VAPID_PRIVATE_KEY:-}" || -n "${MESH_VAPID_PUBLIC_KEY:-}" ]]; then
  [[ -n "${MESH_VAPID_PRIVATE_KEY:-}" && -n "${MESH_VAPID_PUBLIC_KEY:-}" ]] || \
    fail "set both MESH_VAPID_PRIVATE_KEY and MESH_VAPID_PUBLIC_KEY, or neither"
  if ! gcloud secrets describe "$VAPID_SECRET" --project "$PROJECT_ID" >/dev/null 2>&1; then
    printf '%s' "$MESH_VAPID_PRIVATE_KEY" | gcloud secrets create "$VAPID_SECRET" --project "$PROJECT_ID" \
      --replication-policy=automatic --data-file=-
  else
    printf '%s' "$MESH_VAPID_PRIVATE_KEY" | gcloud secrets versions add "$VAPID_SECRET" --project "$PROJECT_ID" --data-file=-
  fi
  gcloud secrets add-iam-policy-binding "$VAPID_SECRET" --project "$PROJECT_ID" --member="$HUB_MEMBER" \
    --role=roles/secretmanager.secretAccessor >/dev/null
  SECRETS="$SECRETS,MESH_VAPID_PRIVATE_KEY=$VAPID_SECRET:latest"
  ENV_VARS="$ENV_VARS,MESH_VAPID_PUBLIC_KEY=$MESH_VAPID_PUBLIC_KEY"
fi

gcloud builds submit --project "$PROJECT_ID" --config deploy/cloudbuild.yaml \
  --substitutions="_IMAGE=$IMAGE" .
gcloud run deploy "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --image "$IMAGE" \
  --service-account="$SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com" \
  --set-env-vars="$ENV_VARS" \
  --set-secrets="$SECRETS" --allow-unauthenticated --max-instances=1 --min-instances=0 \
  --concurrency=80 --cpu=1 --memory=1Gi --timeout=3600

URL="$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" \
  --format='value(status.url)')"
echo "deployed: $URL"
echo "next: HUB_URL=$URL MESH_HUB_TOKEN=<same-secret> python -m node.daemon"
