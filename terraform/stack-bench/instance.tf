resource "aws_ebs_volume" "a" {
  count             = local.enabled
  availability_zone = aws_subnet.bench[0].availability_zone
  size              = var.data_volume_gb
  type              = "gp3"
  iops              = var.data_iops
  throughput        = var.data_throughput

  tags = {
    Name = "${var.project_tag}-data-a"
    role = "bench-replica-a"
  }
}

resource "aws_ebs_volume" "c" {
  count             = local.enabled
  availability_zone = aws_subnet.bench[0].availability_zone
  size              = var.data_volume_gb
  type              = "gp3"
  iops              = var.data_iops
  throughput        = var.data_throughput

  tags = {
    Name = "${var.project_tag}-data-c"
    role = "bench-replica-c"
  }
}

resource "aws_ebs_volume" "b" {
  count             = local.enabled
  availability_zone = aws_subnet.bench[0].availability_zone
  size              = var.data_volume_gb
  type              = "gp3"
  iops              = var.data_iops
  throughput        = var.data_throughput

  tags = {
    Name = "${var.project_tag}-data-b"
    role = "bench-replica-b"
  }
}

resource "aws_instance" "bench" {
  count = local.enabled

  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.bench[0].id
  vpc_security_group_ids      = [aws_security_group.bench[0].id]
  iam_instance_profile        = aws_iam_instance_profile.bench[0].name
  user_data_replace_on_change = true

  root_block_device {
    volume_size = var.root_volume_gb
    volume_type = "gp3"
  }

  user_data = base64encode(templatefile("${path.module}/userdata.sh.tpl", {
    region  = var.aws_region
    bucket  = aws_s3_bucket.bench[0].bucket
    vol_a   = aws_ebs_volume.a[0].id
    vol_b   = aws_ebs_volume.b[0].id
    vol_c   = aws_ebs_volume.c[0].id
  }))

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  tags = {
    Name = var.project_tag
    role = "lgtm-victoria-bench"
  }
}

resource "aws_volume_attachment" "a" {
  count       = local.enabled
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.a[0].id
  instance_id = aws_instance.bench[0].id
}

resource "aws_volume_attachment" "b" {
  count       = local.enabled
  device_name = "/dev/sdg"
  volume_id   = aws_ebs_volume.b[0].id
  instance_id = aws_instance.bench[0].id
}

resource "aws_volume_attachment" "c" {
  count       = local.enabled
  device_name = "/dev/sdh"
  volume_id   = aws_ebs_volume.c[0].id
  instance_id = aws_instance.bench[0].id
}
