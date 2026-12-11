resource "aws_security_group" "lab_host" {
  count       = local.lab_count
  name        = "${var.project_tag}-colocated-network-lab"
  # Do not reword: a changed description forces SG replacement (destroy/recreate under a live instance).
  description = "Colocated ContainerLab + k3s ktranslate-golden (SSM; OTLP egress)"
  vpc_id      = var.vpc_id

  # NetBox UI via public NLB (client IP preserved).
  # - netbox_ui_cidrs: operator home/office
  # - netbox_ui_allow_grafana_cloud: 0.0.0.0/0 for Grafana Cloud Infinity (lab)
  dynamic "ingress" {
    for_each = length(local.netbox_ui_ingress_cidrs) > 0 ? [1] : []
    content {
      description = "NetBox UI (TCP 8000) from allowed CIDRs"
      from_port   = 8000
      to_port     = 8000
      protocol    = "tcp"
      cidr_blocks = local.netbox_ui_ingress_cidrs
    }
  }

  # NLB health checks originate from within the VPC.
  dynamic "ingress" {
    for_each = length(local.netbox_ui_ingress_cidrs) > 0 ? [1] : []
    content {
      description = "NetBox UI health checks from VPC"
      from_port   = 8000
      to_port     = 8000
      protocol    = "tcp"
      cidr_blocks = [data.aws_vpc.selected.cidr_block]
    }
  }

  # Circuit-fault webhook via the same public NLB (Grafana Cloud Infinity + dashboard actions).
  dynamic "ingress" {
    for_each = length(local.netbox_ui_ingress_cidrs) > 0 ? [1] : []
    content {
      description = "Lab fault webhook (TCP 8788) from allowed CIDRs"
      from_port   = 8788
      to_port     = 8788
      protocol    = "tcp"
      cidr_blocks = local.netbox_ui_ingress_cidrs
    }
  }

  dynamic "ingress" {
    for_each = length(local.netbox_ui_ingress_cidrs) > 0 ? [1] : []
    content {
      description = "Lab fault webhook health checks from VPC"
      from_port   = 8788
      to_port     = 8788
      protocol    = "tcp"
      cidr_blocks = [data.aws_vpc.selected.cidr_block]
    }
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_tag}-colocated-network-lab"
  }

  # The live lab's ingress was tuned by hand (dev hub app on 3000, operator CIDRs). The rules above
  # seed a new stack; on an existing one Terraform leaves them alone instead of revoking the extras.
  lifecycle {
    ignore_changes = [description, ingress]
  }
}
