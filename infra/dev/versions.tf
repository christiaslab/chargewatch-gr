terraform {
  required_version = ">= 1.8.0, < 2.0.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }

  # Partial configuration: pass the bootstrap state bucket at init time via
  # `tofu init -backend-config="bucket=<state-bucket>"`.
  backend "gcs" {
    prefix = "chargewatch/dev"
  }
}
