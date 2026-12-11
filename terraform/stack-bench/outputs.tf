output "instance_id" {
  value = try(aws_instance.bench[0].id, null)
}

output "bucket" {
  value = try(aws_s3_bucket.bench[0].bucket, null)
}

output "region" {
  value = var.aws_region
}

output "instance_type" {
  value = var.instance_type
}

output "ssm_command" {
  value = try("aws ssm start-session --profile mvr --region ${var.aws_region} --target ${aws_instance.bench[0].id}", null)
}
