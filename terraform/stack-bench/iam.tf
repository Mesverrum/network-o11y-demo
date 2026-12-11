resource "aws_iam_role" "bench" {
  count = local.enabled
  name  = "${var.project_tag}-host"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  count      = local.enabled
  role       = aws_iam_role.bench[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "blocks" {
  count = local.enabled
  name  = "${var.project_tag}-blocks"
  role  = aws_iam_role.bench[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "s3:ListBucket",
        "s3:GetBucketLocation",
        "s3:ListBucketMultipartUploads"
      ]
      Resource = aws_s3_bucket.bench[0].arn
    }, {
      Effect = "Allow"
      Action = [
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:AbortMultipartUpload",
        "s3:ListMultipartUploadParts"
      ]
      Resource = "${aws_s3_bucket.bench[0].arn}/*"
    }]
  })
}

resource "aws_iam_instance_profile" "bench" {
  count = local.enabled
  name  = "${var.project_tag}-host"
  role  = aws_iam_role.bench[0].name
}
