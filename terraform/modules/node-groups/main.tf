variable "cluster_name"   { type = string }
variable "subnet_ids"     { type = list(string) }
variable "instance_types" { type = list(string) }
variable "desired_size"   { type = number }
variable "min_size"       { type = number }
variable "max_size"       { type = number }
variable "node_role_arn"  { type = string }

resource "aws_eks_node_group" "primary" {
  cluster_name    = var.cluster_name
  node_group_name = "primary"
  node_role_arn   = var.node_role_arn
  subnet_ids      = var.subnet_ids
  instance_types  = var.instance_types

  scaling_config {
    desired_size = var.desired_size
    min_size     = var.min_size
    max_size     = var.max_size
  }

  update_config { max_unavailable = 1 }

  tags = {
    "k8s.io/cluster-autoscaler/enabled"             = "true"
    "k8s.io/cluster-autoscaler/${var.cluster_name}" = "owned"
  }
}

output "node_group_name" { value = aws_eks_node_group.primary.node_group_name }
