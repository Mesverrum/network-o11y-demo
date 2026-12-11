data "aws_caller_identity" "current" {}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    # Standard AL2023 only. The "al2023-ami-minimal-*" images match a looser pattern, newest wins,
    # and they ship without amazon-ssm-agent, so the host never registers with SSM.
    values = ["al2023-ami-2023.*-kernel-*-x86_64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}
