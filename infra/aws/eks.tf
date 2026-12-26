locals {
  cluster_policies = concat(["AmazonEKSClusterPolicy"], local.auto ? [
    "AmazonEKSComputePolicy", "AmazonEKSBlockStoragePolicyV2", "AmazonEKSLoadBalancingPolicy", "AmazonEKSNetworkingPolicy"
  ] : [])
  node_policies = concat(["AmazonEC2ContainerRegistryPullOnly"], local.auto ? [
    "AmazonEKSWorkerNodeMinimalPolicy"
  ] : ["AmazonEKSWorkerNodePolicy", "AmazonEKS_CNI_Policy"])
}

resource "aws_iam_role" "control" {
  for_each    = local.cluster
  name_prefix = "${var.name}-eks-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "eks.amazonaws.com" }
      Action = local.auto ? ["sts:AssumeRole", "sts:TagSession"] : ["sts:AssumeRole"]
    }]
  })
}

resource "aws_iam_role_policy_attachment" "control" {
  for_each   = length(local.cluster) > 0 ? toset(local.cluster_policies) : toset([])
  role       = aws_iam_role.control["main"].name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

resource "aws_iam_role" "node" {
  for_each    = local.cluster
  name_prefix = "${var.name}-node-"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "node" {
  for_each   = length(local.cluster) > 0 ? toset(local.node_policies) : toset([])
  role       = aws_iam_role.node["main"].name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

resource "aws_cloudwatch_log_group" "control" {
  for_each          = local.cluster
  name              = "/aws/eks/${var.name}/cluster"
  retention_in_days = 30
}

resource "aws_eks_cluster" "app" {
  for_each                      = local.cluster
  name                          = var.name
  role_arn                      = aws_iam_role.control[each.key].arn
  version                       = each.value.version
  deletion_protection           = true
  enabled_cluster_log_types     = ["api", "audit", "authenticator", "controllerManager", "scheduler"]
  bootstrap_self_managed_addons = false
  encryption_config {
    resources = ["secrets"]
    provider { key_arn = each.value.kms_key_arn }
  }
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }
  vpc_config {
    subnet_ids              = var.private_subnets
    endpoint_public_access  = false
    endpoint_private_access = true
  }
  dynamic "compute_config" {
    for_each = local.auto ? [1] : []
    content {
      enabled       = true
      node_pools    = ["system", "general-purpose"]
      node_role_arn = aws_iam_role.node[each.key].arn
    }
  }
  dynamic "storage_config" {
    for_each = local.auto ? [1] : []
    content {
      block_storage { enabled = true }
    }
  }
  kubernetes_network_config {
    ip_family = "ipv4"
    dynamic "elastic_load_balancing" {
      for_each = local.auto ? [1] : []
      content { enabled = true }
    }
  }
  depends_on = [terraform_data.guard, aws_cloudwatch_log_group.control, aws_iam_role_policy_attachment.control, aws_iam_role_policy_attachment.node]
}

resource "aws_vpc_security_group_ingress_rule" "operator" {
  for_each                     = local.cluster
  security_group_id            = aws_eks_cluster.app[each.key].vpc_config[0].cluster_security_group_id
  referenced_security_group_id = each.value.operator_sg
  description                  = "Private Kubernetes API from management hosts"
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_eks_access_entry" "operator" {
  for_each      = local.cluster
  cluster_name  = aws_eks_cluster.app[each.key].name
  principal_arn = each.value.admin_role_arn
}

resource "aws_eks_access_policy_association" "operator" {
  for_each      = local.cluster
  cluster_name  = aws_eks_cluster.app[each.key].name
  principal_arn = aws_eks_access_entry.operator[each.key].principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope { type = "cluster" }
}

# Install networking before starting the managed nodes. Auto Mode supplies these capabilities.
# 관리형 노드 시작 전에 네트워크를 설치한다. Auto Mode는 해당 기능을 제공한다.
resource "aws_eks_addon" "network" {
  for_each     = length(local.managed) > 0 ? toset(["vpc-cni", "kube-proxy", "eks-pod-identity-agent"]) : toset([])
  cluster_name = aws_eks_cluster.app["main"].name
  addon_name   = each.key
}

resource "aws_launch_template" "node" {
  for_each    = local.managed
  name_prefix = "${var.name}-"
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 40
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }
}

resource "aws_eks_node_group" "app" {
  for_each        = local.managed
  cluster_name    = aws_eks_cluster.app[each.key].name
  node_group_name = "${var.name}-workers"
  node_role_arn   = aws_iam_role.node[each.key].arn
  subnet_ids      = var.private_subnets
  ami_type        = "AL2023_x86_64_STANDARD"
  capacity_type   = "ON_DEMAND"
  instance_types  = [each.value.instance_type]
  launch_template {
    id      = aws_launch_template.node[each.key].id
    version = aws_launch_template.node[each.key].latest_version
  }
  scaling_config {
    min_size     = 2
    desired_size = 2
    max_size     = 4
  }
  update_config { max_unavailable = 1 }
  depends_on = [aws_eks_addon.network, aws_iam_role_policy_attachment.node]
}

resource "aws_eks_addon" "dns" {
  for_each     = local.managed
  cluster_name = aws_eks_cluster.app[each.key].name
  addon_name   = "coredns"
  depends_on   = [aws_eks_node_group.app]
}

resource "aws_iam_role" "efs" {
  for_each    = local.efs_clusters
  name_prefix = "${var.name}-efs-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "pods.eks.amazonaws.com" }
      Action = ["sts:AssumeRole", "sts:TagSession"]
      Condition = { StringEquals = {
        "aws:RequestTag/eks-cluster-name"           = var.name
        "aws:RequestTag/kubernetes-namespace"       = "kube-system"
        "aws:RequestTag/kubernetes-service-account" = "efs-csi-controller-sa"
      } }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "efs" {
  for_each   = local.efs_clusters
  role       = aws_iam_role.efs[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEFSCSIDriverPolicy"
}

resource "aws_eks_addon" "efs" {
  for_each     = local.efs_clusters
  cluster_name = aws_eks_cluster.app[each.key].name
  addon_name   = "aws-efs-csi-driver"
  pod_identity_association {
    role_arn        = aws_iam_role.efs[each.key].arn
    service_account = "efs-csi-controller-sa"
  }
  depends_on = [aws_iam_role_policy_attachment.efs, aws_eks_addon.dns]
}

output "helm_values" {
  value = length(local.cluster) == 0 ? null : {
    mode           = var.eks.mode
    host           = var.host
    image          = var.image
    replicas       = var.replicas
    certificateArn = var.certificate_arn
    subnets        = sort(tolist(var.private_subnets))
    clientCidr     = var.client_cidr
    env            = local.app_env
    volumeHandle   = local.s3 ? null : "${aws_efs_file_system.app[0].id}::${aws_efs_access_point.app[0].id}"
  }
}
