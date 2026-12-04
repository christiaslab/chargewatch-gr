#!/usr/bin/env bash
# Apply the Artifact Registry cleanup policy (scripts/artifact-cleanup.json) to the
# repository that `gcloud run deploy --source` pushes the logger's images to.
#
# Usage: scripts/artifact-cleanup.sh --dry-run | --apply
#
#   --dry-run  set the policy in dry-run mode: Artifact Registry logs what it would
#              delete and deletes nothing. Run this first and read the audit log.
#   --apply    set the same policy live.
#
# The policy keeps the three most recent logger images (the serving revision plus two
# rollback targets) and deletes anything else older than 30 days. A Keep rule wins over
# a Delete rule. Before setting it, the script checks that the serving revision's image
# is among the kept ones and aborts otherwise: deleting it would leave the logger
# unable to start a new instance.
#
# Not part of setup-gcp.sh: the repository only exists after the first deploy.sh run.
# Idempotent: safe to re-run.

set -euo pipefail

MODE="${1:-}"
case "${MODE}" in
  --dry-run) DRY_RUN_FLAG="--dry-run" ;;
  --apply) DRY_RUN_FLAG="--no-dry-run" ;;
  *)
    echo "usage: $0 --dry-run | --apply" >&2
    exit 2
    ;;
esac

PROJECT_ID="${PROJECT_ID:-chargewatch-gr}"
REGION="${REGION:-europe-west1}"
SERVICE_NAME="${SERVICE_NAME:-chargewatch-logger}"
REPOSITORY="cloud-run-source-deploy"
POLICY_FILE="$(dirname "${BASH_SOURCE[0]}")/artifact-cleanup.json"
IMAGE_PATH="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPOSITORY}/${SERVICE_NAME}"

echo "==> project=${PROJECT_ID} region=${REGION} repository=${REPOSITORY} mode=${MODE}"

gcloud artifacts repositories describe "${REPOSITORY}" \
  --project "${PROJECT_ID}" --location "${REGION}" --format="value(name)" >/dev/null

KEEP_COUNT="$(python3 -c '
import json, sys
policies = json.load(open(sys.argv[1]))
print(next(p["mostRecentVersions"]["keepCount"] for p in policies if p["action"]["type"] == "Keep"))
' "${POLICY_FILE}")"

echo "==> preflight: serving image is among the ${KEEP_COUNT} most recent"
SERVING_REVISION="$(gcloud run services describe "${SERVICE_NAME}" \
  --project "${PROJECT_ID}" --region "${REGION}" \
  --format="value(status.traffic[0].revisionName)")"
SERVING_DIGEST="$(gcloud run revisions describe "${SERVING_REVISION}" \
  --project "${PROJECT_ID}" --region "${REGION}" \
  --format="value(status.imageDigest)")"
SERVING_DIGEST="${SERVING_DIGEST##*@}"
RECENT_DIGESTS="$(gcloud artifacts docker images list "${IMAGE_PATH}" \
  --sort-by="~createTime" --limit "${KEEP_COUNT}" --format="value(version)")"
if [[ -z "${SERVING_DIGEST}" ]] || ! grep -qx "${SERVING_DIGEST}" <<<"${RECENT_DIGESTS}"; then
  echo "    ABORT: serving revision ${SERVING_REVISION} (${SERVING_DIGEST:-no digest})" \
    "is not among the ${KEEP_COUNT} most recent images; the policy could delete it" >&2
  exit 1
fi
echo "    ok: ${SERVING_REVISION} ${SERVING_DIGEST}"

echo "==> setting cleanup policy (${DRY_RUN_FLAG})"
gcloud artifacts repositories set-cleanup-policies "${REPOSITORY}" \
  --project "${PROJECT_ID}" --location "${REGION}" \
  --policy "${POLICY_FILE}" "${DRY_RUN_FLAG}"

echo "==> verify"
gcloud artifacts repositories describe "${REPOSITORY}" \
  --project "${PROJECT_ID}" --location "${REGION}" \
  --format="yaml(cleanupPolicies,cleanupPolicyDryRun)"
