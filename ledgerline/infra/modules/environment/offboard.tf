# ---------------------------------------------------------------- offboarding (Chapter 13)

# Exporting and deleting a tenant (app/tenant_data.py) is an operator's job,
# never the app's. scripts/offboard.ps1 runs it as a one-off task from the
# migrate task definition (the deployed image, and the database owner's
# credentials: the app's user can't delete audit or usage events, by design),
# with this role in place of the migrate task's role. It has what the app's
# role deliberately lacks: deleting objects, including every old version (the
# documents bucket is versioned, so a plain delete only hides a file behind a
# delete marker). Nothing runs with it unless someone starts that task, and
# every start is in CloudTrail.

resource "aws_iam_role" "offboard" {
  name               = "${local.name}-offboard"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "offboard" {
  statement {
    sid       = "ListDocumentsAndVersions"
    actions   = ["s3:ListBucket", "s3:ListBucketVersions"]
    resources = [module.documents.arn]
  }
  statement {
    sid = "ReadWriteDeleteDocuments"
    actions = [
      "s3:GetObject", "s3:GetObjectVersion", "s3:PutObject",
      "s3:DeleteObject", "s3:DeleteObjectVersion",
    ]
    resources = ["${module.documents.arn}/*"]
  }
}

resource "aws_iam_role_policy" "offboard" {
  name   = "offboard"
  role   = aws_iam_role.offboard.id
  policy = data.aws_iam_policy_document.offboard.json
}
