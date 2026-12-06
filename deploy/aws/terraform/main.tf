data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_caller_identity" "current" {}

resource "random_id" "suffix" {
  byte_length = 4
}

resource "random_password" "dbadmin" {
  length  = 24
  special = false
}

resource "random_password" "grafana" {
  length  = 24
  special = false
}

locals {
  az          = data.aws_availability_zones.available.names[0]
  bucket_name = lower("${var.project_name}-${random_id.suffix.hex}")
  admin_cidrs = distinct(concat([var.admin_cidr], var.additional_admin_cidrs))
  tags = {
    Project   = var.project_name
    ManagedBy = "terraform"
  }
}

# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${var.project_name}-vpc" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "${var.project_name}-igw" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.public_subnet_cidr
  availability_zone       = local.az
  map_public_ip_on_launch = true

  tags = { Name = "${var.project_name}-public" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = { Name = "${var.project_name}-public" }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# ---------------------------------------------------------------------------
# S3 artifact bucket
# ---------------------------------------------------------------------------

resource "aws_s3_bucket" "artifacts" {
  bucket        = local.bucket_name
  force_destroy = true

  tags = { Name = "${var.project_name}-artifacts" }
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id

  rule {
    id     = "expire-demo-artifacts"
    status = "Enabled"

    filter {
      prefix = ""
    }

    expiration {
      days = 30
    }
  }
}

# ---------------------------------------------------------------------------
# IAM: SSM access, S3 artifact access, and read of the generated DB password
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "demo" {
  name               = "${var.project_name}-ec2"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.demo.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "instance" {
  statement {
    sid    = "ArtifactBucket"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
    ]
    resources = [
      aws_s3_bucket.artifacts.arn,
      "${aws_s3_bucket.artifacts.arn}/*",
    ]
  }

  statement {
    sid     = "ReadDbPassword"
    effect  = "Allow"
    actions = ["ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.db_password_parameter_name}",
      "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.grafana_password_parameter_name}",
    ]
  }

  statement {
    sid       = "DecryptDbPassword"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "instance" {
  name   = "${var.project_name}-instance"
  role   = aws_iam_role.demo.id
  policy = data.aws_iam_policy_document.instance.json
}

resource "aws_iam_instance_profile" "demo" {
  name = "${var.project_name}-ec2"
  role = aws_iam_role.demo.name
}

resource "aws_ssm_parameter" "dbadmin_password" {
  name        = var.db_password_parameter_name
  description = "Generated dbadmin password for the Vertica OpenTelemetry demo"
  type        = "SecureString"
  value       = random_password.dbadmin.result
  overwrite   = true
}

resource "aws_ssm_parameter" "grafana_password" {
  name        = var.grafana_password_parameter_name
  description = "Generated Grafana admin password for the Vertica OpenTelemetry demo"
  type        = "SecureString"
  value       = random_password.grafana.result
  overwrite   = true
}

# ---------------------------------------------------------------------------
# Security groups
# ---------------------------------------------------------------------------

resource "aws_security_group" "vertica" {
  name_prefix = "${var.project_name}-vertica-"
  description = "Vertica demo node"
  vpc_id      = aws_vpc.main.id

  ingress {
    description = "SSH from administrator"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = local.admin_cidrs
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.project_name}-vertica" }
}

resource "aws_security_group" "observability" {
  name_prefix = "${var.project_name}-obs-"
  description = "Collector, Prometheus, Loki, Grafana"
  vpc_id      = aws_vpc.main.id

  ingress {
    description = "SSH from administrator"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = local.admin_cidrs
  }

  ingress {
    description = "Grafana from administrator"
    from_port   = 3000
    to_port     = 3000
    protocol    = "tcp"
    cidr_blocks = local.admin_cidrs
  }

  ingress {
    description = "Prometheus UI/API from administrator"
    from_port   = 9090
    to_port     = 9090
    protocol    = "tcp"
    cidr_blocks = local.admin_cidrs
  }

  ingress {
    description = "Loki API from administrator"
    from_port   = 3100
    to_port     = 3100
    protocol    = "tcp"
    cidr_blocks = local.admin_cidrs
  }

  ingress {
    description     = "OTLP gRPC from Vertica node"
    from_port       = 4317
    to_port         = 4317
    protocol        = "tcp"
    security_groups = [aws_security_group.vertica.id]
  }

  ingress {
    description     = "OTLP HTTP from Vertica node"
    from_port       = 4318
    to_port         = 4318
    protocol        = "tcp"
    security_groups = [aws_security_group.vertica.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.project_name}-observability" }
}

# ---------------------------------------------------------------------------
# EBS data volumes
# ---------------------------------------------------------------------------

resource "aws_ebs_volume" "vertica_data" {
  availability_zone = local.az
  size              = var.vertica_data_volume_size
  type              = "gp3"
  iops              = 6000
  throughput        = 250
  encrypted         = true

  tags = { Name = "${var.project_name}-vertica-data" }
}

resource "aws_ebs_volume" "observability_data" {
  availability_zone = local.az
  size              = var.observability_data_volume_size
  type              = "gp3"
  iops              = 3000
  throughput        = 125
  encrypted         = true

  tags = { Name = "${var.project_name}-obs-data" }
}

# ---------------------------------------------------------------------------
# Instances
# ---------------------------------------------------------------------------

resource "aws_instance" "vertica" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.vertica_instance_type
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.vertica.id]
  key_name                    = var.key_name
  iam_instance_profile        = aws_iam_instance_profile.demo.name
  associate_public_ip_address = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_size           = var.vertica_root_volume_size
    volume_type           = "gp3"
    iops                  = 6000
    throughput            = 250
    encrypted             = true
    delete_on_termination = true
  }

  user_data = file("${path.module}/../scripts/cloud-init-common.sh")

  tags = { Name = "${var.project_name}-vertica" }
}

resource "aws_instance" "observability" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.observability_instance_type
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.observability.id]
  key_name                    = var.key_name
  iam_instance_profile        = aws_iam_instance_profile.demo.name
  associate_public_ip_address = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  root_block_device {
    volume_size           = var.observability_root_volume_size
    volume_type           = "gp3"
    iops                  = 3000
    throughput            = 125
    encrypted             = true
    delete_on_termination = true
  }

  user_data = file("${path.module}/../scripts/cloud-init-common.sh")

  tags = { Name = "${var.project_name}-observability" }
}

resource "aws_volume_attachment" "vertica_data" {
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.vertica_data.id
  instance_id = aws_instance.vertica.id
}

resource "aws_volume_attachment" "observability_data" {
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.observability_data.id
  instance_id = aws_instance.observability.id
}

resource "aws_eip" "vertica" {
  domain   = "vpc"
  instance = aws_instance.vertica.id
  tags     = { Name = "${var.project_name}-vertica" }
}

resource "aws_eip" "observability" {
  domain   = "vpc"
  instance = aws_instance.observability.id
  tags     = { Name = "${var.project_name}-observability" }
}
