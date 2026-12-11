variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "aws_profile" {
  type    = string
  default = ""
}

variable "lab_enabled" {
  description = "When false, the bench instance, disks, and bucket are destroyed."
  type        = bool
  default     = true
}

variable "instance_type" {
  description = "One host runs one stack at a time. 16 vCPU / 64 GiB leaves room for the durable process sets."
  type        = string
  default     = "m6i.4xlarge"
}

variable "root_volume_gb" {
  type    = number
  default = 40
}

variable "data_volume_gb" {
  description = "Size of each of the two identical gp3 data disks."
  type        = number
  default     = 100
}

variable "data_iops" {
  type    = number
  default = 3000
}

variable "data_throughput" {
  description = "gp3 throughput in MiB/s, applied to both data disks."
  type        = number
  default     = 250
}

variable "project_tag" {
  type    = string
  default = "stack-bench"
}
