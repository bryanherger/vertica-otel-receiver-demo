variable "aws_region" {
  description = "AWS region for the demo"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Short prefix for AWS resource names"
  type        = string
  default     = "vertica-otel-demo"
}

variable "admin_cidr" {
  description = "Your public IP in CIDR form, for SSH and Grafana access (for example 203.0.113.10/32)"
  type        = string

  validation {
    condition     = can(cidrhost(var.admin_cidr, 0))
    error_message = "admin_cidr must be a valid CIDR, for example 203.0.113.10/32."
  }
}

variable "additional_admin_cidrs" {
  description = "Additional public IPs in CIDR form that may reach SSH, Grafana, Prometheus, and Loki."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for cidr in var.additional_admin_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every additional_admin_cidrs entry must be a valid CIDR, for example 198.51.100.20/32."
  }
}

variable "key_name" {
  description = "Existing EC2 key pair name for SSH access"
  type        = string
}

variable "vpc_cidr" {
  description = "VPC CIDR"
  type        = string
  default     = "10.42.0.0/16"
}

variable "public_subnet_cidr" {
  description = "Public subnet CIDR"
  type        = string
  default     = "10.42.10.0/24"
}

variable "vertica_instance_type" {
  description = "Vertica EC2 instance type"
  type        = string
  default     = "m6i.2xlarge"
}

variable "observability_instance_type" {
  description = "Observability EC2 instance type"
  type        = string
  default     = "t3.large"
}

variable "vertica_root_volume_size" {
  description = "Vertica root EBS volume size in GiB"
  type        = number
  default     = 100
}

variable "vertica_data_volume_size" {
  description = "Vertica data EBS volume size in GiB"
  type        = number
  default     = 200
}

variable "observability_root_volume_size" {
  description = "Observability root EBS volume size in GiB"
  type        = number
  default     = 50
}

variable "observability_data_volume_size" {
  description = "Observability data EBS volume size in GiB"
  type        = number
  default     = 100
}

variable "db_name" {
  description = "Vertica database name"
  type        = string
  default     = "demo"
}

variable "db_password_parameter_name" {
  description = "SSM SecureString parameter that stores the generated dbadmin password"
  type        = string
  default     = "/vertica-otel-demo/dbadmin-password"
}

variable "grafana_password_parameter_name" {
  description = "SSM SecureString parameter that stores the generated Grafana admin password"
  type        = string
  default     = "/vertica-otel-demo/grafana-admin-password"
}

variable "vertica_deb_key" {
  description = "S3 key for the Vertica .deb package"
  type        = string
  default     = "install/vertica_26.3.0-3_amd64.deb"
}

variable "vertica_license_key" {
  description = "S3 key for a Vertica license file. Required for Vertica 26.3; Community Edition is no longer supported."
  type        = string
  default     = ""

  validation {
    condition     = var.vertica_license_key == "" || can(regex("^[^/].*", var.vertica_license_key))
    error_message = "vertica_license_key must be an S3 object key, not an absolute path."
  }
}

variable "project_tarball_key" {
  description = "S3 key for the packaged receiver repository"
  type        = string
  default     = "artifacts/vertica-otel-demo.tar.gz"
}
