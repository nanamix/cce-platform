# Use synthetic resources for plan-only tests. / 모의 리소스로 계획 단계만 검사한다.
mock_provider "aws" {
  mock_data "aws_ecs_cluster" {
    defaults = {
      arn    = "arn:aws:ecs:ap-northeast-2:123456789012:cluster/shared"
      id     = "arn:aws:ecs:ap-northeast-2:123456789012:cluster/shared"
      status = "ACTIVE"
    }
  }
  mock_data "aws_lb_listener" {
    defaults = {
      load_balancer_arn = "arn:aws:elasticloadbalancing:ap-northeast-2:123456789012:loadbalancer/app/shared/1234567890abcdef"
      protocol          = "HTTPS"
      port              = 443
    }
  }
  mock_data "aws_lb" {
    defaults = {
      internal           = true
      load_balancer_type = "application"
      vpc_id             = "vpc-0123456789abcdef0"
      security_groups    = ["sg-0123456789abcdef2"]
      dns_name           = "internal-shared.example.org"
    }
  }
  mock_data "aws_rds_cluster" {
    defaults = {
      arn                    = "arn:aws:rds:ap-northeast-2:123456789012:cluster:shared-db"
      endpoint               = "shared-db.cluster-abcdefghijkl.ap-northeast-2.rds.amazonaws.com"
      engine                 = "aurora-mysql"
      port                   = 3306
      storage_encrypted      = true
      db_subnet_group_name   = "shared-db-subnets"
      vpc_security_group_ids = ["sg-0123456789abcdef3"]
      master_username        = "dbowner"
    }
  }
  mock_data "aws_db_subnet_group" {
    defaults = { vpc_id = "vpc-0123456789abcdef0" }
  }
}

override_data {
  target = data.aws_subnet.private["subnet-0123456789abcdef0"]
  values = { vpc_id = "vpc-0123456789abcdef0", availability_zone_id = "apne2-az1", map_public_ip_on_launch = false }
}
override_data {
  target = data.aws_subnet.private["subnet-0123456789abcdef1"]
  values = { vpc_id = "vpc-0123456789abcdef0", availability_zone_id = "apne2-az2", map_public_ip_on_launch = false }
}

variables {
  runtime                   = "ecs"
  name                      = "cce-dev"
  region                    = "ap-northeast-2"
  account_id                = "123456789012"
  vpc_id                    = "vpc-0123456789abcdef0"
  private_subnets           = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
  client_cidr               = "10.42.1.0/24"
  host                      = "cce.example.org"
  certificate_arn           = null
  image                     = "123456789012.dkr.ecr.ap-northeast-2.amazonaws.com/cce@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  ecs_endpoint_sg           = "sg-0123456789abcdef1"
  ecs_secret_arn            = "arn:aws:secretsmanager:ap-northeast-2:123456789012:secret:cce-dev-abc123"
  existing_ecs_cluster_name = "shared"
  existing_alb = {
    listener_arn      = "arn:aws:elasticloadbalancing:ap-northeast-2:123456789012:listener/app/shared/1234567890abcdef/1234567890abcdef"
    security_group_id = "sg-0123456789abcdef2"
    priority          = 310
  }
  existing_aurora = {
    cluster_identifier = "shared-db"
    security_group_id  = "sg-0123456789abcdef3"
    database           = "cce_dev"
    username           = "cce_app"
  }
}

run "reuse_mysql_s3" {
  command = plan
  variables {
    report_bucket = "cce-test-private-reports"
    ecs_start     = true
  }
  assert {
    condition = (
      length(aws_ecs_cluster.app) == 0 && length(aws_lb.app) == 0 && length(aws_lb_listener.app) == 0 &&
      length(aws_security_group.alb) == 0 && length(aws_db_instance.app) == 0 && length(aws_db_subnet_group.app) == 0 &&
      length(aws_efs_file_system.app) == 0 && length(aws_security_group.storage) == 0 &&
      aws_ecs_service.app[0].cluster == data.aws_ecs_cluster.existing[0].arn &&
      aws_ecs_service.app[0].desired_count == 2 && output.ecs_alb_dns == "internal-shared.example.org"
    )
    error_message = "공유 ECS·ALB·Aurora 및 S3를 선택하면 전용 클러스터·ALB·DB·EFS를 만들지 않습니다."
  }
  assert {
    condition = (
      aws_lb_listener_rule.app[0].listener_arn == var.existing_alb.listener_arn &&
      aws_lb_listener_rule.app[0].priority == var.existing_alb.priority &&
      anytrue([for c in aws_lb_listener_rule.app[0].condition : try(contains(one(c.host_header).values, var.host), false)]) &&
      anytrue([for c in aws_lb_listener_rule.app[0].condition : try(contains(one(c.source_ip).values, var.client_cidr), false)]) &&
      aws_vpc_security_group_ingress_rule.task[0].referenced_security_group_id == var.existing_alb.security_group_id
    )
    error_message = "기존 리스너에는 지정한 호스트와 원본 CIDR에 한해 CCE로 전달하는 규칙이 필요합니다."
  }
  assert {
    condition = (
      output.db_host == data.aws_rds_cluster.existing[0].endpoint && local.app_env.CCE_AURORA_HOST == output.db_host &&
      output.db_port == 3306 && local.app_env.CCE_AURORA_PORT == "3306" && local.app_env.CCE_AURORA_CA == "/run/cce/aurora-ca.pem" &&
      local.app_env.CCE_AURORA_ENGINE == "aurora-mysql" && local.app_env.CCE_AURORA_SSLMODE == "verify-full" &&
      local.app_env.CCE_AURORA_DATABASE == var.existing_aurora.database && local.app_env.CCE_AURORA_USER == var.existing_aurora.username &&
      !contains(keys(local.app_env), "CCE_PG_HOST") && !contains(local.secret_keys, "CCE_PG_PASSWORD") &&
      contains(local.secret_keys, "CCE_AURORA_CA_PEM") && contains(local.secret_keys, "CCE_AURORA_PASSWORD") &&
      aws_vpc_security_group_egress_rule.storage["db"].referenced_security_group_id == var.existing_aurora.security_group_id &&
      aws_vpc_security_group_egress_rule.storage["db"].from_port == 3306 && aws_vpc_security_group_egress_rule.storage["db"].to_port == 3306
    )
    error_message = "Aurora MySQL Writer와 전용 앱 계정, CA 검증 및 대상 DB 보안 그룹의 실제 포트가 필요합니다."
  }
}

run "reuse_postgresql_efs" {
  command = plan
  override_data {
    target = data.aws_rds_cluster.existing[0]
    values = {
      arn                    = "arn:aws:rds:ap-northeast-2:123456789012:cluster:shared-db"
      endpoint               = "shared-db.cluster-abcdefghijkl.ap-northeast-2.rds.amazonaws.com"
      engine                 = "aurora-postgresql"
      port                   = 5432
      storage_encrypted      = true
      db_subnet_group_name   = "shared-db-subnets"
      vpc_security_group_ids = ["sg-0123456789abcdef3"]
      master_username        = "dbowner"
    }
  }
  assert {
    condition = (
      local.app_env.CCE_AURORA_ENGINE == "aurora-postgresql" &&
      aws_vpc_security_group_egress_rule.storage["db"].from_port == 5432 &&
      length(aws_db_instance.app) == 0 && length(aws_efs_file_system.app) == 1 &&
      length(aws_security_group.storage) == 1 && contains(keys(aws_security_group.storage), "reports") &&
      aws_ecs_service.app[0].desired_count == 0
    )
    error_message = "기존 Aurora PostgreSQL 사용 시 기본 EFS와 초기 태스크 0개 설정을 유지해야 합니다."
  }
}

run "reuse_compute_with_dedicated_rds" {
  command = plan
  variables { existing_aurora = null }
  assert {
    condition = (
      length(aws_ecs_cluster.app) == 0 && length(aws_lb.app) == 0 && length(aws_lb_listener_rule.app) == 1 &&
      length(aws_db_subnet_group.app) == 1 && aws_db_instance.app[0].multi_az &&
      aws_db_instance.app[0].storage_encrypted && !aws_db_instance.app[0].publicly_accessible &&
      contains(local.secret_keys, "CCE_PG_PASSWORD") && !contains(local.secret_keys, "CCE_AURORA_PASSWORD")
    )
    error_message = "ECS와 ALB만 재사용할 때는 기존 전용 RDS 보호 설정과 PostgreSQL 암호 키를 유지해야 합니다."
  }
}

run "reject_public_alb" {
  command = plan
  override_data {
    target = data.aws_lb.existing[0]
    values = {
      internal           = false
      load_balancer_type = "application"
      vpc_id             = "vpc-0123456789abcdef0"
      security_groups    = ["sg-0123456789abcdef2"]
    }
  }
  expect_failures = [data.aws_lb.existing[0]]
}

run "reject_unattached_db_sg" {
  command = plan
  variables {
    existing_aurora = merge(var.existing_aurora, { security_group_id = "sg-0123456789abcdef4" })
  }
  expect_failures = [data.aws_rds_cluster.existing[0]]
}

run "reject_cross_vpc_aurora" {
  command = plan
  override_data {
    target = data.aws_db_subnet_group.existing[0]
    values = { vpc_id = "vpc-0123456789abcdef1" }
  }
  expect_failures = [data.aws_db_subnet_group.existing[0]]
}

run "reuse_cluster_only" {
  command = plan
  variables {
    existing_alb    = null
    existing_aurora = null
    certificate_arn = "arn:aws:acm:ap-northeast-2:123456789012:certificate/01234567-1234-1234-1234-123456789012"
  }
  assert {
    condition = (
      length(aws_ecs_cluster.app) == 0 && aws_lb.app[0].internal &&
      length(aws_lb_listener.app) == 1 && length(aws_lb_listener_rule.app) == 0 &&
      length(aws_vpc_security_group_egress_rule.backend) == 1 &&
      length(aws_vpc_security_group_ingress_rule.client) == 1 &&
      aws_db_instance.app[0].multi_az && output.db_port == 5432
    )
    error_message = "클러스터만 재사용할 때 전용 ALB와 전용 DB의 동작을 유지해야 합니다."
  }
}

run "reject_inactive_cluster" {
  command = plan
  override_data {
    target = data.aws_ecs_cluster.existing[0]
    values = {
      arn    = "arn:aws:ecs:ap-northeast-2:123456789012:cluster/shared"
      status = "INACTIVE"
    }
  }
  expect_failures = [data.aws_ecs_cluster.existing[0]]
}

run "reject_plain_http_listener" {
  command = plan
  override_data {
    target = data.aws_lb_listener.existing[0]
    values = {
      load_balancer_arn = "arn:aws:elasticloadbalancing:ap-northeast-2:123456789012:loadbalancer/app/shared/1234567890abcdef"
      protocol          = "HTTP"
      port              = 80
    }
  }
  expect_failures = [data.aws_lb_listener.existing[0]]
}

run "reject_invalid_priority" {
  command = plan
  variables {
    existing_alb = merge(var.existing_alb, { priority = 50001 })
  }
  expect_failures = [var.existing_alb]
}

run "reject_shared_certificate_change" {
  command = plan
  variables {
    certificate_arn = "arn:aws:acm:ap-northeast-2:123456789012:certificate/01234567-1234-1234-1234-123456789012"
  }
  expect_failures = [terraform_data.guard]
}

run "reject_unattached_alb_sg" {
  command = plan
  variables {
    existing_alb = merge(var.existing_alb, { security_group_id = "sg-0123456789abcdef4" })
  }
  expect_failures = [data.aws_lb.existing[0]]
}

run "reject_db_owner" {
  command = plan
  variables {
    existing_aurora = merge(var.existing_aurora, { username = "dbowner" })
  }
  expect_failures = [data.aws_rds_cluster.existing[0]]
}

run "reject_shared_maintenance" {
  command = plan
  variables { maintenance_sg = "sg-0123456789abcdef4" }
  expect_failures = [terraform_data.guard]
}

run "reject_foreign_listener" {
  command = plan
  variables {
    existing_alb = merge(var.existing_alb, { listener_arn = replace(var.existing_alb.listener_arn, "123456789012:", "111111111111:") })
  }
  expect_failures = [var.existing_alb]
}

run "reject_unencrypted_aurora" {
  command = plan
  override_data {
    target = data.aws_rds_cluster.existing[0]
    values = {
      arn                    = "arn:aws:rds:ap-northeast-2:123456789012:cluster:shared-db"
      endpoint               = "shared-db.cluster-abcdefghijkl.ap-northeast-2.rds.amazonaws.com"
      engine                 = "aurora-mysql"
      port                   = 3306
      storage_encrypted      = false
      db_subnet_group_name   = "shared-db-subnets"
      vpc_security_group_ids = ["sg-0123456789abcdef3"]
      master_username        = "dbowner"
    }
  }
  expect_failures = [data.aws_rds_cluster.existing[0]]
}
