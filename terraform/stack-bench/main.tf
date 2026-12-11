provider "aws" {
  region  = var.aws_region
  profile = var.aws_profile != "" ? var.aws_profile : null

  default_tags {
    tags = {
      project    = var.project_tag
      managed_by = "terraform"
      component  = "lgtm-victoria-bench"
    }
  }
}

locals {
  enabled = var.lab_enabled ? 1 : 0
}

data "aws_caller_identity" "current" {}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023*-kernel-*-x86_64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_vpc" "bench" {
  count                = local.enabled
  cidr_block           = "10.90.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${var.project_tag}-vpc"
  }
}

resource "aws_internet_gateway" "bench" {
  count  = local.enabled
  vpc_id = aws_vpc.bench[0].id

  tags = {
    Name = "${var.project_tag}-igw"
  }
}

resource "aws_subnet" "bench" {
  count                   = local.enabled
  vpc_id                  = aws_vpc.bench[0].id
  cidr_block              = "10.90.1.0/24"
  map_public_ip_on_launch = true
  availability_zone       = "${var.aws_region}a"

  tags = {
    Name = "${var.project_tag}-public"
  }
}

resource "aws_route_table" "bench" {
  count  = local.enabled
  vpc_id = aws_vpc.bench[0].id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.bench[0].id
  }

  tags = {
    Name = "${var.project_tag}-public"
  }
}

resource "aws_route_table_association" "bench" {
  count          = local.enabled
  subnet_id      = aws_subnet.bench[0].id
  route_table_id = aws_route_table.bench[0].id
}

resource "aws_security_group" "bench" {
  count       = local.enabled
  name        = "${var.project_tag}-host"
  description = "SSM and egress only. No inbound bench ports."
  vpc_id      = aws_vpc.bench[0].id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_tag}-host"
  }
}

resource "aws_s3_bucket" "bench" {
  count         = local.enabled
  bucket        = "${var.project_tag}-${data.aws_caller_identity.current.account_id}"
  force_destroy = true

  tags = {
    Name = "${var.project_tag}-blocks"
  }
}

resource "aws_s3_bucket_public_access_block" "bench" {
  count                   = local.enabled
  bucket                  = aws_s3_bucket.bench[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "bench" {
  count  = local.enabled
  bucket = aws_s3_bucket.bench[0].id

  rule {
    id     = "expire-bench-objects"
    status = "Enabled"

    filter {}

    expiration {
      days = 3
    }
  }
}
