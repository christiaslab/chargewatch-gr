# Dev Infrastructure (OpenTofu)

This directory defines the isolated dev GCP project for ChargeWatch GR using OpenTofu (decisions 12, 17, and 23).

Production stays untouched on `scripts/setup-gcp.sh` and `scripts/deploy.sh`. Do not point this configuration at the production project or production buckets. The owner runs all provisioning commands by hand.

## Prerequisites

1. Install OpenTofu:
   ```sh
   brew install opentofu
   ```
2. Create a separate dev GCP project in the Cloud Console and link it to billing.
3. Create a monthly budget alert on the dev project: 5 EUR gross (uncheck all Savings options in Scope so trial credits do not mask spend), with alerts at 50%, 90%, and 100% actual plus 100% forecasted.
4. Set the active project and authenticate Application Default Credentials with the dev quota project:
   ```sh
   gcloud config set project <dev-project-id>
   gcloud auth application-default login
   gcloud auth application-default set-quota-project <dev-project-id>
   ```

## One-time remote state bucket bootstrap

Create a dedicated GCS bucket for OpenTofu state before running `tofu init`:

```sh
gcloud storage buckets create gs://<state-bucket> \
  --project=<dev-project-id> \
  --location=europe-west1 \
  --uniform-bucket-level-access \
  --public-access-prevention

gcloud storage buckets update gs://<state-bucket> --versioning
```

## Init, plan, and apply

From `infra/dev/`:

```sh
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your dev project ID, unique bucket names, and optional alert_email.

tofu init -backend-config="bucket=<state-bucket>"
tofu plan
tofu apply
```

Never commit `terraform.tfvars` or any `.tfstate` file. Both are gitignored.

## Neon catalog secret (M2)

OpenTofu creates only the Secret Manager secret container (`chargewatch-dev-neon-catalog-url` by default) and grants `roles/secretmanager.secretAccessor` to the lake batch service account. Never put secret values in `.tf` or `.tfvars` files.

When M2 starts, add the secret version out-of-band without putting the URL in shell history:

```sh
read -rs NEON_URL && printf '%s' "${NEON_URL}" | gcloud secrets versions add chargewatch-dev-neon-catalog-url \
  --project=<dev-project-id> \
  --data-file=- && unset NEON_URL
```

Note: `tofu destroy` deletes the Secret Manager container and any out-of-band secret versions stored inside it, unlike non-empty GCS buckets which `force_destroy = false` protects.
