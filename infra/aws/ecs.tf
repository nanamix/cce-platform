locals {
  ecs_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ecs:${var.region}:${var.account_id}:*" }
      }
    }]
  })
}

resource "aws_security_group" "task" {
  count       = local.ecs ? 1 : 0
  name_prefix = "${var.name}-task-"
  vpc_id      = var.vpc_id
  description = "CCE tasks"
}

resource "aws_security_group" "alb" {
  count       = local.create_alb ? 1 : 0
  name_prefix = "${var.name}-alb-"
  vpc_id      = var.vpc_id
  description = "CCE internal ALB"
}

resource "aws_vpc_security_group_ingress_rule" "client" {
  count             = local.create_alb ? 1 : 0
  security_group_id = aws_security_group.alb[0].id
  cidr_ipv4         = var.client_cidr
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "Approved client network"
}

resource "aws_vpc_security_group_egress_rule" "backend" {
  count                        = local.create_alb ? 1 : 0
  security_group_id            = aws_security_group.alb[0].id
  referenced_security_group_id = aws_security_group.task[0].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
  description                  = "Gunicorn TLS"
}

resource "aws_vpc_security_group_ingress_rule" "task" {
  count                        = local.ecs ? 1 : 0
  security_group_id            = aws_security_group.task[0].id
  referenced_security_group_id = local.shared_alb ? var.existing_alb.security_group_id : aws_security_group.alb[0].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
  description                  = "Internal ALB only"
}

resource "aws_vpc_security_group_egress_rule" "storage" {
  for_each                     = local.ecs ? local.storage_ports : {}
  security_group_id            = aws_security_group.task[0].id
  referenced_security_group_id = each.key == "db" && local.shared_db ? var.existing_aurora.security_group_id : aws_security_group.storage[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
  description                  = "CCE ${each.key}"
}

resource "aws_vpc_security_group_egress_rule" "https" {
  count                        = local.ecs && var.ecs_endpoint_sg != null ? 1 : 0
  security_group_id            = aws_security_group.task[0].id
  referenced_security_group_id = var.ecs_endpoint_sg
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  description                  = "HTTPS to AWS APIs and ECR via private routing"
}

data "aws_prefix_list" "s3" {
  count = local.ecs ? 1 : 0
  name  = "com.amazonaws.${var.region}.s3"
}

resource "aws_vpc_security_group_egress_rule" "layers" {
  count             = local.ecs ? 1 : 0
  security_group_id = aws_security_group.task[0].id
  prefix_list_id    = data.aws_prefix_list.s3[0].id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "ECR layers and optional reports through the regional S3 gateway endpoint"
}

output "ecs_task_sg" { value = try(aws_security_group.task[0].id, null) }

resource "aws_lb" "app" {
  count                      = local.create_alb ? 1 : 0
  name                       = var.name
  internal                   = true
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb[0].id]
  subnets                    = var.private_subnets
  drop_invalid_header_fields = true
  enable_deletion_protection = true
  lifecycle { prevent_destroy = true }
}

resource "aws_lb_target_group" "app" {
  count                = local.ecs ? 1 : 0
  vpc_id               = var.vpc_id
  port                 = 8443
  protocol             = "HTTPS"
  target_type          = "ip"
  deregistration_delay = 45
  health_check {
    path              = "/healthz"
    protocol          = "HTTPS"
    matcher           = "200"
    healthy_threshold = 2
  }
}

resource "aws_lb_listener" "app" {
  count             = local.create_alb ? 1 : 0
  load_balancer_arn = aws_lb.app[0].arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.certificate_arn
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app[0].arn
  }
}

resource "aws_iam_role" "ecs" {
  for_each           = local.ecs ? toset(["execution", "task"]) : toset([])
  name_prefix        = "${var.name}-${each.key}-"
  assume_role_policy = local.ecs_trust
}

resource "aws_iam_role_policy" "execution" {
  count = local.ecs_enabled ? 1 : 0
  role  = aws_iam_role.ecs["execution"].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
      { Effect = "Allow", Action = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"], Resource = "arn:aws:ecr:${var.region}:${var.account_id}:repository/${split("@", split(".amazonaws.com/", var.image)[1])[0]}" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.ecs[0].arn}:*" },
      { Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = var.ecs_secret_arn }
    ]
  })
}

resource "aws_iam_role_policy" "task" {
  count = local.ecs ? 1 : 0
  role  = aws_iam_role.ecs["task"].id
  policy = local.s3 ? local.reports_policy : jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Action = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
      Resource  = aws_efs_file_system.app[0].arn
      Condition = { StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.app[0].arn } }
    }]
  })
}

resource "aws_cloudwatch_log_group" "ecs" {
  count             = local.ecs ? 1 : 0
  name              = "/ecs/${var.name}"
  retention_in_days = 30
}

resource "aws_ecs_cluster" "app" {
  count = local.ecs && !local.shared_cluster ? 1 : 0
  name  = var.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  lifecycle { prevent_destroy = true }
}

resource "aws_ecs_task_definition" "app" {
  count                    = local.ecs_enabled ? 1 : 0
  family                   = var.name
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ecs["execution"].arn
  task_role_arn            = aws_iam_role.ecs["task"].arn

  volume { name = "runtime" }
  dynamic "volume" {
    for_each = local.s3 ? [] : [1]
    content {
      name = "reports"
      efs_volume_configuration {
        file_system_id     = aws_efs_file_system.app[0].id
        transit_encryption = "ENABLED"
        authorization_config {
          access_point_id = aws_efs_access_point.app[0].id
          iam             = "ENABLED"
        }
      }
    }
  }
  container_definitions = jsonencode([{
    name                   = "web", image = var.image, essential = true, user = "10001:10001"
    command                = ["python", "start_aws.py"]
    readonlyRootFilesystem = true
    linuxParameters        = { capabilities = { drop = ["ALL"] } }
    stopTimeout            = 60
    portMappings           = [{ containerPort = 8443, protocol = "tcp" }]
    mountPoints = concat([
      { sourceVolume = "runtime", containerPath = "/run/cce", readOnly = false }], local.s3 ? [] : [
      { sourceVolume = "reports", containerPath = "/var/lib/cce", readOnly = false }
    ])
    environment = [for k, v in local.app_env : { name = k, value = v }]
    secrets     = [for k in local.secret_keys : { name = k, valueFrom = "${var.ecs_secret_arn}:${k}::" }]
    healthCheck = {
      command  = ["CMD", "python", "healthcheck.py"]
      interval = 30, timeout = 8, startPeriod = 60, retries = 3
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.ecs[0].name
        awslogs-region        = var.region
        awslogs-stream-prefix = "web"
      }
    }
  }])
}

resource "aws_ecs_service" "app" {
  count                             = local.ecs_enabled ? 1 : 0
  name                              = var.name
  cluster                           = local.shared_cluster ? data.aws_ecs_cluster.existing[0].arn : aws_ecs_cluster.app[0].id
  launch_type                       = "FARGATE"
  platform_version                  = "1.4.0"
  enable_ecs_managed_tags           = true
  propagate_tags                    = "SERVICE"
  tags                              = { CCEWorkload = var.name }
  task_definition                   = aws_ecs_task_definition.app[0].arn
  desired_count                     = var.ecs_start ? var.replicas : 0
  health_check_grace_period_seconds = 90
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    assign_public_ip = false
    security_groups  = [aws_security_group.task[0].id]
    subnets          = var.private_subnets
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.app[0].arn
    container_name   = "web"
    container_port   = 8443
  }
  depends_on = [terraform_data.guard, aws_lb_listener_rule.app, data.aws_db_subnet_group.existing, aws_lb_listener.app, aws_efs_mount_target.app, aws_efs_file_system_policy.app, aws_iam_role_policy.execution, aws_iam_role_policy.task, aws_vpc_security_group_ingress_rule.storage, aws_vpc_security_group_egress_rule.storage, aws_vpc_security_group_egress_rule.https, aws_vpc_security_group_egress_rule.layers]
}

output "ecs_alb_dns" { value = local.shared_alb ? data.aws_lb.existing[0].dns_name : try(aws_lb.app[0].dns_name, null) }
