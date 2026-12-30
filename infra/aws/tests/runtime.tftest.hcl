mock_provider "aws" {}

override_data {
  target = data.aws_subnet.private["subnet-0123456789abcdef0"]
  values = { vpc_id = "vpc-0123456789abcdef0", availability_zone_id = "apne2-az1", map_public_ip_on_launch = false }
}
override_data {
  target = data.aws_subnet.private["subnet-0123456789abcdef1"]
  values = { vpc_id = "vpc-0123456789abcdef0", availability_zone_id = "apne2-az2", map_public_ip_on_launch = false }
}

variables {
  name            = "cce-dev"
  runtime         = "eks"
  region          = "ap-northeast-2"
  account_id      = "123456789012"
  vpc_id          = "vpc-0123456789abcdef0"
  private_subnets = ["subnet-0123456789abcdef0", "subnet-0123456789abcdef1"]
  client_cidr     = "10.42.1.0/24"
  host            = "cce.example.org"
  certificate_arn = "arn:aws:acm:ap-northeast-2:123456789012:certificate/01234567-1234-1234-1234-123456789012"
  image           = "123456789012.dkr.ecr.ap-northeast-2.amazonaws.com/cce@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  eks = {
    version        = "1.35"
    operator_sg    = "sg-0123456789abcdef0"
    admin_role_arn = "arn:aws:iam::123456789012:role/cce-admin"
    kms_key_arn    = "arn:aws:kms:ap-northeast-2:123456789012:key/01234567-1234-1234-1234-123456789012"
  }
}

run "managed_default" {
  command = plan
  assert {
    condition     = output.helm_values.mode == "managed" && length(aws_eks_node_group.app) == 1 && length(aws_eks_addon.network) == 3 && length(aws_iam_role_policy_attachment.control) == 1 && length(aws_ecs_cluster.app) == 0
    error_message = "기본값으로 관리형 노드 그룹만 생성해야 합니다."
  }
  assert {
    condition     = !aws_eks_cluster.app["main"].vpc_config[0].endpoint_public_access && !aws_db_instance.app[0].publicly_accessible && aws_db_instance.app[0].multi_az && aws_efs_file_system.app[0].encrypted && length(aws_vpc_security_group_ingress_rule.maintenance) == 0
    error_message = "기본 사설망과 저장소 보호 설정이 필요합니다."
  }
}
run "auto_opt_in" {
  command = plan
  variables {
    eks = merge(var.eks, { mode = "auto" })
  }
  assert {
    condition     = output.helm_values.mode == "auto" && length(aws_eks_node_group.app) == 0 && length(aws_eks_addon.network) == 0 && aws_eks_cluster.app["main"].compute_config[0].enabled && aws_eks_cluster.app["main"].storage_config[0].block_storage[0].enabled && aws_eks_cluster.app["main"].kubernetes_network_config[0].elastic_load_balancing[0].enabled && length(aws_iam_role_policy_attachment.control) == 5
    error_message = "Auto Mode는 자체 노드 풀과 관리 기능을 사용합니다."
  }
}
run "ecs_bootstrap" {
  command = plan
  variables {
    runtime         = "ecs"
    eks             = null
    ecs_endpoint_sg = "sg-0123456789abcdef1"
    ecs_secret_arn  = "arn:aws:secretsmanager:ap-northeast-2:123456789012:secret:cce-dev-abc123"
  }
  assert {
    condition     = length(aws_eks_cluster.app) == 0 && aws_ecs_service.app[0].desired_count == 0 && aws_lb.app[0].internal && !aws_ecs_service.app[0].network_configuration[0].assign_public_ip
    error_message = "초기 ECS 서비스는 태스크 수 0과 내부 ALB를 사용합니다."
  }
}
run "ecs_ready" {
  command = plan
  variables {
    runtime         = "ecs"
    eks             = null
    ecs_start       = true
    ecs_endpoint_sg = "sg-0123456789abcdef1"
    ecs_secret_arn  = "arn:aws:secretsmanager:ap-northeast-2:123456789012:secret:cce-dev-abc123"
  }
  assert {
    condition     = aws_ecs_service.app[0].enable_ecs_managed_tags && aws_ecs_service.app[0].propagate_tags == "SERVICE" && aws_ecs_service.app[0].tags["CCEWorkload"] == var.name
    error_message = "ECS 태스크에 비용 할당 태그 전파가 필요합니다."
  }
  assert {
    condition     = aws_ecs_service.app[0].desired_count == 2 && aws_lb_target_group.app[0].health_check[0].protocol == "HTTPS"
    error_message = "서비스 시작 시 두 개의 태스크와 HTTPS 상태 확인이 필요합니다."
  }
}
run "reject_mixed" {
  command = plan
  variables { ecs_start = true }
  expect_failures = [terraform_data.guard]
}
run "reject_foreign_certificate" {
  command = plan
  variables { certificate_arn = "arn:aws:acm:ap-northeast-2:111111111111:certificate/other" }
  expect_failures = [terraform_data.guard]
}
run "reject_public_ingress" {
  command = plan
  variables { client_cidr = "0.0.0.0/0" }
  expect_failures = [var.client_cidr]
}

# Render the Helm chart from the actual planned output, with synthetic endpoints.
# 테스트용 엔드포인트를 사용해 실제 계획 출력으로 Helm 차트를 렌더링한다.
override_resource {
  target          = aws_db_instance.app
  override_during = plan
  values          = { address = "db.example.org" }
}
override_resource {
  target          = aws_efs_file_system.app
  override_during = plan
  values          = { id = "fs-0123456789abcdef0" }
}
override_resource {
  target          = aws_efs_access_point.app
  override_during = plan
  values          = { id = "fsap-0123456789abcdef0" }
}

run "reject_floating_tag" {
  command = plan
  variables { image = "123456789012.dkr.ecr.ap-northeast-2.amazonaws.com/cce:latest" }
  expect_failures = [var.image]
}
run "reject_single_az" {
  command = plan
  override_data {
    target = data.aws_subnet.private["subnet-0123456789abcdef1"]
    values = { vpc_id = "vpc-0123456789abcdef0", availability_zone_id = "apne2-az1", map_public_ip_on_launch = false }
  }
  expect_failures = [terraform_data.guard]
}

run "managed_s3" {
  command = plan
  variables { report_bucket = "cce-test-private-reports" }
  assert {
    condition     = length(aws_efs_file_system.app) == 0 && length(aws_efs_mount_target.app) == 0 && length(aws_eks_addon.efs) == 0 && length(aws_security_group.storage) == 1 && aws_eks_pod_identity_association.reports["main"].service_account == "cce-reports" && aws_eks_pod_identity_association.reports["main"].namespace == "cce"
    error_message = "S3 환경에서 EFS를 제거하고 웹 Pod의 전용 역할을 연결해야 합니다."
  }
}

run "auto_s3" {
  command = plan
  variables {
    report_bucket = "cce-test-private-reports"
    eks           = merge(var.eks, { mode = "auto" })
  }
  assert {
    condition     = length(aws_efs_access_point.app) == 0 && length(aws_eks_addon.efs) == 0 && length(aws_eks_pod_identity_association.reports) == 1 && output.helm_values.env.CCE_REPORT_STORAGE == "s3"
    error_message = "Auto Mode의 S3 설정과 Pod Identity를 확인하세요."
  }
}

run "ecs_s3" {
  command = plan
  variables {
    report_bucket   = "cce-test-private-reports"
    runtime         = "ecs"
    eks             = null
    ecs_endpoint_sg = "sg-0123456789abcdef1"
    ecs_secret_arn  = "arn:aws:secretsmanager:ap-northeast-2:123456789012:secret:cce-dev-abc123"
  }
  assert {
    condition     = length(aws_ecs_task_definition.app[0].volume) == 1 && length(aws_efs_file_system.app) == 0 && length(aws_vpc_security_group_egress_rule.storage) == 1 && local.app_env.CCE_DATA_DIR == "/run/cce/data" && jsondecode(aws_iam_role_policy.task[0].policy).Statement[2].Resource == "arn:aws:s3:::cce-test-private-reports/reports/report_*.xml.enc"
    error_message = "ECS S3 태스크는 임시 런타임 볼륨과 지정된 보고서 경로만 사용해야 합니다."
  }
}

run "reject_bucket_path" {
  command = plan
  variables { report_bucket = "bucket/*" }
  expect_failures = [var.report_bucket]
}

run "reject_eks_reuse" {
  command = plan
  variables { existing_ecs_cluster_name = "shared" }
  expect_failures = [terraform_data.guard]
}
