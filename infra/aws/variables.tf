variable "runtime" {
  type = string
  validation {
    condition     = contains(["ecs", "eks"], var.runtime)
    error_message = "ecs 또는 eks를 명시하세요."
  }
}

variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,21}[a-z0-9]$", var.name)) && !strcontains(var.name, "--")
    error_message = "환경 이름은 소문자로 시작하는 영숫자와 단일 하이픈 3~23자입니다."
  }
}

variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "대상 AWS 계정 ID 12자리가 필요합니다."
  }
}

variable "region" { type = string }
variable "vpc_id" { type = string }

variable "private_subnets" {
  type = set(string)
  validation {
    condition     = length(var.private_subnets) >= 2
    error_message = "서로 다른 AZ의 사설 서브넷이 두 개 이상 필요합니다."
  }
}

variable "client_cidr" {
  type = string
  validation {
    condition     = can(cidrnetmask(var.client_cidr)) && try(tonumber(split("/", var.client_cidr)[1]) >= 8, false)
    error_message = "내부 ALB에 접근할 제한된 IPv4 CIDR을 지정하세요."
  }
}

variable "host" {
  type = string
  validation {
    condition     = length(var.host) <= 253 && can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$", var.host))
    error_message = "포트나 와일드카드가 없는 DNS 이름이 필요합니다."
  }
}

variable "image" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}\\.dkr\\.ecr\\.[a-z0-9-]+\\.amazonaws\\.com/[a-z0-9._/-]+@sha256:[a-f0-9]{64}$", var.image))
    error_message = "ECR 이미지를 SHA-256 digest로 고정하세요."
  }
}
variable "certificate_arn" {
  type        = string
  default     = null
  description = "새 리스너 또는 EKS에서 사용하는 ACM 인증서입니다. 공유 리스너에서는 생략합니다."
}
variable "ecs_endpoint_sg" {
  type        = string
  default     = null
  description = "ECR, Logs, Secrets Manager 사설 인터페이스 엔드포인트 전용 SG"
}
variable "ecs_secret_arn" {
  type    = string
  default = null
}

variable "eks" {
  type = object({
    version        = string
    admin_role_arn = string
    kms_key_arn    = string
    operator_sg    = string
    mode           = optional(string, "managed")
    instance_type  = optional(string, "m6i.large")
  })
  default = null
  validation {
    condition     = var.eks == null ? true : contains(["managed", "auto"], var.eks.mode)
    error_message = "EKS는 managed 또는 auto를 선택하세요."
  }
}

variable "replicas" {
  type    = number
  default = 2
  validation {
    condition     = var.replicas >= 2 && var.replicas <= 10 && floor(var.replicas) == var.replicas
    error_message = "복제 수는 2~10 사이의 정수입니다."
  }
}

variable "ecs_start" {
  type        = bool
  default     = false
  description = "DB와 런타임 비밀 준비 후에만 ECS 서비스를 시작합니다."
}

locals {
  eks = var.runtime == "eks"
  ecs = var.runtime == "ecs"
  # Invalid runtime-specific inputs must fail before resource creation.
  # 실행 환경에 맞지 않는 입력은 리소스 생성 전에 차단한다.
  cluster     = local.eks && var.eks != null ? { main = var.eks } : {}
  managed     = { for k, v in local.cluster : k => v if v.mode == "managed" }
  auto        = length(local.cluster) > 0 && length(local.managed) == 0
  ecs_enabled = local.ecs && var.ecs_secret_arn != null
}

data "aws_subnet" "private" {
  for_each = var.private_subnets
  id       = each.key
}

resource "terraform_data" "guard" {
  input            = var.runtime
  triggers_replace = [var.runtime, try(var.eks.mode, null)]
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = local.eks ? (var.eks != null && var.ecs_secret_arn == null && var.ecs_endpoint_sg == null && !var.ecs_start) : (var.eks == null && var.ecs_secret_arn != null && var.ecs_endpoint_sg != null)
      error_message = "EKS 설정 또는 ECS Secret ARN과 엔드포인트 SG 중 선택한 런타임에 필요한 것만 지정하세요."
    }
    precondition {
      condition     = local.eks ? try(startswith(var.eks.admin_role_arn, "arn:aws:iam::${var.account_id}:role/") && can(regex("^1\\.[0-9]+$", var.eks.version)), false) : try(startswith(var.ecs_secret_arn, "arn:aws:secretsmanager:${var.region}:${var.account_id}:secret:"), false)
      error_message = "EKS 버전과 같은 계정의 운영자 역할 또는 같은 계정·리전의 ECS Secret ARN이 필요합니다."
    }
    precondition {
      condition     = local.eks ? try(startswith(var.eks.kms_key_arn, "arn:aws:kms:${var.region}:${var.account_id}:key/"), false) : try(can(regex("^arn:aws:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+-[a-zA-Z0-9]{6}$", var.ecs_secret_arn)), false)
      error_message = "같은 계정·리전의 EKS KMS 키 ARN 또는 와일드카드 없는 전체 ECS Secret ARN을 지정하세요."
    }
    precondition {
      condition     = local.ecs || (var.existing_alb == null && var.existing_ecs_cluster_name == null && var.existing_aurora == null)
      error_message = "기존 클러스터·ALB·Aurora 재사용은 ECS에서만 지원합니다."
    }
    precondition {
      condition     = !local.shared_db || var.maintenance_sg == null
      error_message = "공유 DB의 관리 접속은 소유자가 허용합니다. maintenance_sg를 생략하세요."
    }
    precondition {
      condition     = local.shared_alb ? var.certificate_arn == null : try(startswith(var.certificate_arn, "arn:aws:acm:${var.region}:${var.account_id}:certificate/"), false)
      error_message = "기존 리스너에서는 certificate_arn을 생략하고 새 리스너·EKS에서는 같은 계정과 리전의 ACM 인증서를 지정하세요."
    }
    precondition {
      condition     = startswith(var.image, "${var.account_id}.dkr.ecr.${var.region}.amazonaws.com/")
      error_message = "이미지는 같은 계정·리전이어야 합니다."
    }
    precondition {
      condition     = alltrue([for s in data.aws_subnet.private : s.vpc_id == var.vpc_id && !s.map_public_ip_on_launch]) && length(toset([for s in data.aws_subnet.private : s.availability_zone_id])) == length(var.private_subnets)
      error_message = "대상 VPC에서 공인 IP 자동 할당이 꺼진 서브넷을 AZ당 하나씩 선택하세요."
    }
  }
}
