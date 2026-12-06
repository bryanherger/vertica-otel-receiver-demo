output "aws_region" {
  value = var.aws_region
}

output "s3_bucket" {
  value = aws_s3_bucket.artifacts.bucket
}

output "db_password_parameter" {
  value = aws_ssm_parameter.dbadmin_password.name
}

output "grafana_password_parameter" {
  value = aws_ssm_parameter.grafana_password.name
}

output "vertica_license_key" {
  value = var.vertica_license_key
}

output "vertica_instance_id" {
  value = aws_instance.vertica.id
}

output "observability_instance_id" {
  value = aws_instance.observability.id
}

output "vertica_public_ip" {
  value = aws_eip.vertica.public_ip
}

output "observability_public_ip" {
  value = aws_eip.observability.public_ip
}

output "vertica_private_ip" {
  value = aws_instance.vertica.private_ip
}

output "observability_private_ip" {
  value = aws_instance.observability.private_ip
}

output "grafana_url" {
  value = "http://${aws_eip.observability.public_ip}:3000"
}

output "prometheus_url" {
  value = "http://${aws_eip.observability.public_ip}:9090"
}

output "loki_url" {
  value = "http://${aws_eip.observability.public_ip}:3100"
}

output "ssh_vertica" {
  value = "ssh -i <your-key.pem> ubuntu@${aws_eip.vertica.public_ip}"
}

output "ssh_observability" {
  value = "ssh -i <your-key.pem> ubuntu@${aws_eip.observability.public_ip}"
}

output "upload_commands" {
  value = join("\n", concat(
    [
      "aws s3 cp /path/to/vertica_26.3.0-3_amd64.deb s3://${aws_s3_bucket.artifacts.bucket}/${var.vertica_deb_key}",
      "aws s3 cp /path/to/vertica-otel-demo.tar.gz s3://${aws_s3_bucket.artifacts.bucket}/${var.project_tarball_key}",
    ],
    var.vertica_license_key == "" ? [] : [
      "aws s3 cp /path/to/vertica_license.xml s3://${aws_s3_bucket.artifacts.bucket}/${var.vertica_license_key}",
    ]
  ))
}
