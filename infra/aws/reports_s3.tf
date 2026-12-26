variable "report_bucket" {
  type        = string
  default     = null
  description = "기존 전용 S3 버킷 이름입니다. 지정하지 않으면 EFS를 사용합니다."
  validation {
    condition     = var.report_bucket == null || can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.report_bucket))
    error_message = "경로나 와일드카드 없이 영문 소문자, 숫자와 하이픈으로 구성된 버킷 이름을 지정하세요."
  }
}

locals {
  s3           = var.report_bucket != null
  s3_clusters  = { for k, v in local.cluster : k => v if local.s3 }
  efs_clusters = { for k, v in local.cluster : k => v if !local.s3 }
  bucket_arn   = local.s3 ? "arn:aws:s3:::${var.report_bucket}" : null
  reports_policy = local.s3 ? jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow", Action = ["s3:GetBucketVersioning", "s3:GetBucketPublicAccessBlock"]
        Resource = local.bucket_arn
      },
      {
        Effect    = "Allow", Action = "s3:ListBucket", Resource = local.bucket_arn
        Condition = { StringEquals = { "s3:prefix" = "reports/" } }
      },
      {
        Effect   = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${local.bucket_arn}/reports/report_*.xml.enc"
      }
    ]
  }) : null
}

# Keep the original EFS state untouched. Pin the bucket for new S3 environments.
# 기존 EFS 상태를 유지하고 새 S3 환경의 버킷 변경을 차단한다.
resource "terraform_data" "report_bucket" {
  count            = local.s3 ? 1 : 0
  triggers_replace = [var.report_bucket, var.account_id, var.region]
  lifecycle { prevent_destroy = true }
}

resource "aws_iam_role" "reports" {
  for_each    = local.s3_clusters
  name_prefix = "${var.name}-reports-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "pods.eks.amazonaws.com" }
      Action = ["sts:AssumeRole", "sts:TagSession"]
      Condition = { StringEquals = {
        "aws:RequestTag/eks-cluster-name"           = var.name
        "aws:RequestTag/kubernetes-namespace"       = "cce"
        "aws:RequestTag/kubernetes-service-account" = "cce-reports"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "reports" {
  for_each = local.s3_clusters
  role     = aws_iam_role.reports[each.key].id
  policy   = local.reports_policy
}

resource "aws_eks_pod_identity_association" "reports" {
  for_each        = local.s3_clusters
  cluster_name    = aws_eks_cluster.app[each.key].name
  namespace       = "cce"
  service_account = "cce-reports"
  role_arn        = aws_iam_role.reports[each.key].arn
  depends_on      = [aws_iam_role_policy.reports, aws_eks_addon.network]
}
