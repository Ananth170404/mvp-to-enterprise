# ---------------------------------------------------------------- documents

# Uploaded invoices. Container disks vanish on every deploy, so files live
# here (STORAGE_BACKEND=s3). Versioning means an overwritten or deleted
# invoice can be recovered for 30 days.
#
# Chapter 13: a customer's data export (offboarding/exports/) is their data,
# not ours to keep: it expires 30 days after it's made. Deletion certificates
# (offboarding/certificates/) are kept.
module "documents" {
  source                  = "../private_bucket"
  name                    = "${local.name}-documents-${local.account_id}"
  noncurrent_version_days = 30
  expire_prefixes         = { "offboarding/exports/" = 30 }
}
