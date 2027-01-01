variable "maintenance_sg" {
  type        = string
  default     = null
  description = "DB 초기화 시에만 사설 관리 호스트의 SG를 허용합니다."
}

resource "aws_vpc_security_group_ingress_rule" "maintenance" {
  count                        = var.maintenance_sg == null || local.shared_db ? 0 : 1
  security_group_id            = aws_security_group.storage["db"].id
  referenced_security_group_id = var.maintenance_sg
  description                  = "Temporary database bootstrap"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

locals {
  db_host             = local.shared_db ? data.aws_rds_cluster.existing[0].endpoint : aws_db_instance.app[0].address
  db_port             = local.shared_db ? data.aws_rds_cluster.existing[0].port : 5432
  owned_storage_ports = { for name, port in local.storage_ports : name => port if name != "db" || !local.shared_db }
  storage_ports       = merge({ db = local.db_port }, local.s3 ? {} : { reports = 2049 })
  compute_sg          = local.ecs ? aws_security_group.task[0].id : try(aws_eks_cluster.app["main"].vpc_config[0].cluster_security_group_id, null)
}

resource "aws_security_group" "storage" {
  for_each    = local.owned_storage_ports
  name_prefix = "${var.name}-${each.key}-"
  description = "CCE ${each.key} private storage"
  vpc_id      = var.vpc_id
  depends_on  = [terraform_data.guard]
}

resource "aws_vpc_security_group_ingress_rule" "storage" {
  for_each                     = local.owned_storage_ports
  security_group_id            = aws_security_group.storage[each.key].id
  referenced_security_group_id = local.compute_sg
  description                  = "Selected CCE compute only"
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

# Preserve existing dedicated DB addresses when enabling conditional creation.
# 전용 DB의 조건부 생성 전환 시 기존 state를 보존한다.
moved {
  from = aws_db_subnet_group.app
  to   = aws_db_subnet_group.app[0]
}
moved {
  from = aws_db_instance.app
  to   = aws_db_instance.app[0]
}

resource "aws_db_subnet_group" "app" {
  count      = local.shared_db ? 0 : 1
  name       = var.name
  subnet_ids = var.private_subnets
}

resource "aws_db_instance" "app" {
  count                           = local.shared_db ? 0 : 1
  identifier                      = var.name
  engine                          = "postgres"
  engine_version                  = "17"
  instance_class                  = "db.t4g.medium"
  allocated_storage               = 30
  storage_type                    = "gp3"
  storage_encrypted               = true
  db_name                         = "cce"
  username                        = "cce_owner"
  manage_master_user_password     = true
  db_subnet_group_name            = aws_db_subnet_group.app[0].name
  vpc_security_group_ids          = [aws_security_group.storage["db"].id]
  publicly_accessible             = false
  multi_az                        = true
  backup_retention_period         = 14
  copy_tags_to_snapshot           = true
  enabled_cloudwatch_logs_exports = ["postgresql", "upgrade"]
  deletion_protection             = true
  skip_final_snapshot             = false
  final_snapshot_identifier       = "${var.name}-final"
  lifecycle { prevent_destroy = true }
}

resource "aws_efs_file_system" "app" {
  count     = local.s3 ? 0 : 1
  encrypted = true
  tags      = { Name = "${var.name}-reports" }
  lifecycle { prevent_destroy = true }
}

resource "aws_efs_backup_policy" "app" {
  count          = local.s3 ? 0 : 1
  file_system_id = aws_efs_file_system.app[0].id
  backup_policy { status = "ENABLED" }
}

resource "aws_efs_mount_target" "app" {
  for_each        = local.s3 ? toset([]) : var.private_subnets
  file_system_id  = aws_efs_file_system.app[0].id
  subnet_id       = each.key
  security_groups = [aws_security_group.storage["reports"].id]
}

resource "aws_efs_access_point" "app" {
  count          = local.s3 ? 0 : 1
  file_system_id = aws_efs_file_system.app[0].id
  posix_user {
    uid = 10001
    gid = 10001
  }
  root_directory {
    path = "/cce"
    creation_info {
      owner_gid   = 10001
      owner_uid   = 10001
      permissions = "0700"
    }
  }
}

resource "aws_efs_file_system_policy" "app" {
  count          = local.s3 ? 0 : 1
  file_system_id = aws_efs_file_system.app[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Deny", Principal = "*", Action = "elasticfilesystem:Client*", Resource = aws_efs_file_system.app[0].arn
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Effect    = "Deny", Principal = "*", Action = "elasticfilesystem:Client*", Resource = aws_efs_file_system.app[0].arn
        Condition = { StringNotEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.app[0].arn } }
      },
      {
        # Static EKS CSI clients mount over TLS without an IAM identity.
        # 고정 EKS CSI 클라이언트는 IAM 자격증명 없이 TLS로 마운트한다.
        Effect   = "Allow", Principal = { AWS = local.ecs ? aws_iam_role.ecs["task"].arn : "*" }
        Action   = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource = aws_efs_file_system.app[0].arn
        Condition = {
          Bool         = { "elasticfilesystem:AccessedViaMountTarget" = "true", "aws:SecureTransport" = "true" }
          StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.app[0].arn }
        }
      }
    ]
  })
}

locals {
  db_env = local.shared_db ? tomap({
    CCE_AURORA_ENGINE   = data.aws_rds_cluster.existing[0].engine
    CCE_AURORA_HOST     = local.db_host
    CCE_AURORA_PORT     = tostring(local.db_port)
    CCE_AURORA_DATABASE = var.existing_aurora.database
    CCE_AURORA_USER     = var.existing_aurora.username
    CCE_AURORA_SSLMODE  = "verify-full"
    CCE_AURORA_CA       = "/run/cce/aurora-ca.pem"
    }) : tomap({
    CCE_PG_HOST     = local.db_host
    CCE_PG_DATABASE = "cce"
    CCE_PG_USER     = "cce"
    CCE_PG_SSLMODE  = "verify-full"
    CCE_PG_CA       = "/run/cce/pg-ca.pem"
  })
  app_env = merge(local.db_env, {
    CCE_HOST           = var.host
    CCE_TLS_CERT       = "/run/cce/tls.crt"
    CCE_TLS_KEY        = "/run/cce/tls.key"
    CCE_DATA_DIR       = local.s3 ? "/run/cce/data" : "/var/lib/cce/data"
    CCE_SERVER_PROFILE = "managed"
    CCE_ALB_HEALTH     = "1"
    TMPDIR             = "/run/cce"
    }, local.s3 ? {
    CCE_REPORT_STORAGE      = "s3"
    CCE_REPORT_BUCKET       = var.report_bucket
    CCE_REPORT_REGION       = var.region
    CCE_REPORT_BUCKET_OWNER = var.account_id
  } : {})
  secret_keys = concat(
    ["CCE_SECRET_KEY", "CCE_REPORT_KEY", "CCE_MFA_KEY", "CCE_AUDIT_KEY"],
    local.shared_db ? ["CCE_AURORA_PASSWORD", "CCE_AURORA_CA_PEM"] : ["CCE_PG_PASSWORD", "CCE_PG_CA_PEM"],
    ["CCE_TLS_CERT_PEM", "CCE_TLS_KEY_PEM"]
  )
}

output "db_host" { value = local.db_host }
output "reports_access_point" { value = local.s3 ? null : aws_efs_access_point.app[0].id }

output "db_port" { value = local.db_port }
