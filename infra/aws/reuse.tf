# Shared resources stay in their owner's state. Only the CCE listener rule is added.
# 공유 자원은 기존 소유자가 관리하며 리스너에는 CCE 규칙만 추가한다.
variable "existing_ecs_cluster_name" {
  type        = string
  default     = null
  description = "기존 ACTIVE ECS 클러스터 이름. 생략하면 전용 클러스터를 생성합니다."
  validation {
    condition     = var.existing_ecs_cluster_name == null || can(regex("^[a-zA-Z0-9_-]{1,255}$", var.existing_ecs_cluster_name))
    error_message = "ECS 클러스터 이름을 지정하세요. ARN과 경로는 허용하지 않습니다."
  }
}

variable "existing_alb" {
  type = object({
    listener_arn      = string
    security_group_id = string
    priority          = number
  })
  default     = null
  description = "기존 내부 ALB의 HTTPS 443 리스너, ALB 전용 SG와 비어 있는 규칙 우선순위입니다."
  validation {
    condition = var.existing_alb == null ? true : try(
      can(regex("^arn:aws:elasticloadbalancing:${var.region}:${var.account_id}:listener/app/[A-Za-z0-9-]+/[a-f0-9]{16}/[a-f0-9]{16}$", var.existing_alb.listener_arn)) &&
      can(regex("^sg-([a-f0-9]{8}|[a-f0-9]{17})$", var.existing_alb.security_group_id)) &&
    var.existing_alb.priority >= 1 && var.existing_alb.priority <= 50000 && floor(var.existing_alb.priority) == var.existing_alb.priority, false)
    error_message = "같은 계정·리전의 ALB 리스너 ARN, SG ID와 1~50000 사이의 정수 우선순위가 필요합니다."
  }
}

variable "existing_aurora" {
  type = object({
    cluster_identifier = string
    security_group_id  = string
    database           = string
    username           = string
  })
  default     = null
  description = "기존 Aurora 클러스터 ID와 DB 전용 SG, CCE 전용 DB 이름과 사용자입니다. 암호는 ECS Secret에서 주입합니다."
  validation {
    condition = var.existing_aurora == null ? true : try(
      can(regex("^[a-z][a-z0-9-]{0,62}$", var.existing_aurora.cluster_identifier)) &&
      !endswith(var.existing_aurora.cluster_identifier, "-") && !strcontains(var.existing_aurora.cluster_identifier, "--") &&
      can(regex("^sg-([a-f0-9]{8}|[a-f0-9]{17})$", var.existing_aurora.security_group_id)) &&
      can(regex("^[a-zA-Z_][a-zA-Z0-9_]{0,62}$", var.existing_aurora.database)) &&
    can(regex("^[a-zA-Z_][a-zA-Z0-9_]{0,31}$", var.existing_aurora.username)), false)
    error_message = "Aurora 클러스터 ID, SG ID와 전용 DB·사용자 식별자를 확인하세요."
  }
}

locals {
  shared_cluster = local.ecs && var.existing_ecs_cluster_name != null
  shared_alb     = local.ecs && var.existing_alb != null
  shared_db      = local.ecs && var.existing_aurora != null
  create_alb     = local.ecs && !local.shared_alb
}

# Pin shared targets. Use a separate state for migrations.
# 공유 대상을 고정한다. 이관에는 별도 state를 사용한다.
resource "terraform_data" "reuse" {
  count = local.shared_cluster || local.shared_alb || local.shared_db ? 1 : 0
  triggers_replace = [
    var.existing_ecs_cluster_name,
    try(var.existing_alb.listener_arn, null),
    try(var.existing_aurora.cluster_identifier, null),
    try(var.existing_aurora.database, null)
  ]
  lifecycle { prevent_destroy = true }
}

data "aws_ecs_cluster" "existing" {
  count        = local.shared_cluster ? 1 : 0
  cluster_name = var.existing_ecs_cluster_name
  lifecycle {
    postcondition {
      condition     = self.status == "ACTIVE" && self.arn == "arn:aws:ecs:${var.region}:${var.account_id}:cluster/${var.existing_ecs_cluster_name}"
      error_message = "같은 계정·리전의 ACTIVE ECS 클러스터가 필요합니다."
    }
  }
}

data "aws_lb_listener" "existing" {
  count = local.shared_alb ? 1 : 0
  arn   = var.existing_alb.listener_arn
  lifecycle {
    postcondition {
      condition     = self.port == 443 && self.protocol == "HTTPS"
      error_message = "기존 리스너는 HTTPS 443이어야 합니다."
    }
  }
}

data "aws_lb" "existing" {
  count = local.shared_alb ? 1 : 0
  arn   = data.aws_lb_listener.existing[0].load_balancer_arn
  lifecycle {
    postcondition {
      condition     = self.internal && self.load_balancer_type == "application" && self.vpc_id == var.vpc_id && contains(self.security_groups, var.existing_alb.security_group_id)
      error_message = "동일 VPC의 내부 ALB와 실제 연결된 ALB 보안 그룹이 필요합니다."
    }
  }
}

resource "aws_lb_listener_rule" "app" {
  count        = local.shared_alb ? 1 : 0
  listener_arn = data.aws_lb_listener.existing[0].arn
  priority     = var.existing_alb.priority
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app[0].arn
  }
  condition {
    host_header { values = [var.host] }
  }
  condition {
    source_ip { values = [var.client_cidr] }
  }
  depends_on = [data.aws_lb.existing, terraform_data.guard]
}

data "aws_rds_cluster" "existing" {
  count              = local.shared_db ? 1 : 0
  cluster_identifier = var.existing_aurora.cluster_identifier
  lifecycle {
    postcondition {
      condition = (
        self.arn == "arn:aws:rds:${var.region}:${var.account_id}:cluster:${var.existing_aurora.cluster_identifier}" &&
        contains(["aurora-mysql", "aurora-postgresql"], self.engine) && self.storage_encrypted &&
        contains(self.vpc_security_group_ids, var.existing_aurora.security_group_id) &&
        lower(self.master_username) != lower(var.existing_aurora.username) &&
        can(regex("^[a-z0-9-]+\\.cluster-[a-z0-9]+\\.${var.region}\\.rds\\.amazonaws\\.com$", self.endpoint))
      )
      error_message = "같은 계정·리전의 암호화된 Aurora Writer, 연결된 SG와 마스터가 아닌 앱 계정이 필요합니다."
    }
  }
}

data "aws_db_subnet_group" "existing" {
  count = local.shared_db ? 1 : 0
  name  = data.aws_rds_cluster.existing[0].db_subnet_group_name
  lifecycle {
    postcondition {
      condition     = self.vpc_id == var.vpc_id
      error_message = "기존 Aurora 클러스터의 DB 서브넷 그룹은 CCE와 같은 VPC에 있어야 합니다."
    }
  }
}
