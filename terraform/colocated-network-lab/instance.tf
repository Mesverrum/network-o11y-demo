resource "aws_ssm_parameter" "fm_token" {
  count = var.lab_enabled && var.fm_token != "" ? 1 : 0

  name      = var.fm_token_param
  type      = "SecureString"
  value     = var.fm_token
  overwrite = true
}

resource "aws_instance" "lab_host" {
  count = local.lab_count

  ami                         = var.ami_id != "" ? var.ami_id : data.aws_ami.al2023.id
  instance_type               = var.instance_type
  subnet_id                   = var.private_subnet_id
  vpc_security_group_ids      = [aws_security_group.lab_host[0].id]
  iam_instance_profile        = aws_iam_instance_profile.lab_host[0].name
  user_data_replace_on_change = true

  lifecycle {
    ignore_changes = [ami]
  }

  root_block_device {
    volume_size = var.root_volume_gb
    volume_type = "gp3"
  }

  user_data = base64encode(templatefile("${path.module}/userdata.sh.tpl", {
    repo_url               = var.repo_url
    repo_branch            = var.repo_branch
    ktrans_host            = var.ktrans_host
    lab_tester_id          = var.lab_tester_id
    gc_otlp_url            = var.gc_otlp_url
    gc_otlp_account        = var.gc_otlp_account
    gc_otlp_key            = var.gc_otlp_key
    gc_otlp_url_2          = var.gc_otlp_url_2
    gc_otlp_account_2      = var.gc_otlp_account_2
    gc_otlp_key_2          = var.gc_otlp_key_2
    ktranslate_image       = var.ktranslate_image
    alloy_image            = var.alloy_image
    ecr_alloy_image        = var.ecr_alloy_image
    fleet_base             = var.fleet_base
    fleet_instance_id      = var.fleet_instance_id
    fm_token_param         = var.fm_token_param
    sidecar_collector_id   = var.sidecar_collector_id
    sidecar_collector_name = var.sidecar_collector_name
    sidecar_attributes     = var.sidecar_attributes
    sidecar_managed        = var.sidecar_managed
  }))

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  tags = {
    Name = "${var.project_tag}-colocated-lab"
    role = "colocated-network-lab"
  }

  depends_on = [aws_iam_role_policy.sidecar_ssm_ecr, aws_ssm_parameter.fm_token]
}
