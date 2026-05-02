terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws        = { source = "hashicorp/aws",        version = "~> 5.60" }
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.31" }
    helm       = { source = "hashicorp/helm",       version = "~> 2.14" }
  }
  # Remote state with locking. Bootstrap once with terraform/bootstrap/ which
  # creates the bucket + DynamoDB table; after that, every other terraform
  # invocation in this directory shares state safely across engineers + CI.
  backend "s3" {
    bucket         = "tracksplitai-tfstate"
    key            = "eks/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "tracksplitai-tfstate-lock"
    encrypt        = true
  }
}

provider "aws" {
  region = var.region
}

module "vpc" {
  source      = "./modules/vpc"
  name        = var.cluster_name
  cidr        = "10.0.0.0/16"
  azs         = var.azs
  cluster_tag = "kubernetes.io/cluster/${var.cluster_name}"
}

module "eks" {
  source                       = "./modules/eks"
  cluster_name                 = var.cluster_name
  cluster_version              = var.cluster_version
  vpc_id                       = module.vpc.vpc_id
  subnet_ids                   = module.vpc.private_subnet_ids
  endpoint_public_access       = var.eks_endpoint_public_access
  endpoint_public_access_cidrs = var.eks_endpoint_public_access_cidrs
}

module "node_groups" {
  source          = "./modules/node-groups"
  cluster_name    = module.eks.cluster_name
  subnet_ids      = module.vpc.private_subnet_ids
  instance_types  = var.node_instance_types
  desired_size    = var.node_desired_size
  min_size        = var.node_min_size
  max_size        = var.node_max_size
  node_role_arn   = module.eks.node_role_arn
  depends_on      = [module.eks]
}

data "aws_eks_cluster_auth" "this" {
  name = module.eks.cluster_name
}

provider "kubernetes" {
  host                   = module.eks.cluster_endpoint
  cluster_ca_certificate = base64decode(module.eks.cluster_ca)
  token                  = data.aws_eks_cluster_auth.this.token
}

provider "helm" {
  kubernetes {
    host                   = module.eks.cluster_endpoint
    cluster_ca_certificate = base64decode(module.eks.cluster_ca)
    token                  = data.aws_eks_cluster_auth.this.token
  }
}

# ECR repositories for every microservice. Image scanning + immutable tags
# guarantee we don't push over a tag that was previously deployed.
resource "aws_ecr_repository" "svc" {
  for_each = toset([
    "api-gateway",
    "auth-service",
    "user-service",
    "expense-service",
    "ai-categorization-service",
    "payment-service",
    "notification-service",
    "analytics-service",
    "frontend",
  ])
  name                 = "tracksplitai/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
}

# NGINX Ingress Controller.
resource "helm_release" "ingress_nginx" {
  name             = "ingress-nginx"
  repository       = "https://kubernetes.github.io/ingress-nginx"
  chart            = "ingress-nginx"
  namespace        = "ingress-nginx"
  create_namespace = true
  depends_on       = [module.node_groups]
}

# AWS Backup plan for any RDS/EBS resources tagged Backup=true. The MongoDB
# pods' EBS volumes pick this up automatically when tagged via the StatefulSet.
resource "aws_backup_vault" "main" {
  name = "${var.cluster_name}-backup"
}

resource "aws_backup_plan" "daily" {
  name = "${var.cluster_name}-daily"
  rule {
    rule_name         = "daily-35d"
    target_vault_name = aws_backup_vault.main.name
    schedule          = "cron(0 5 * * ? *)" # 05:00 UTC daily
    lifecycle { delete_after = 35 }
  }
}
