variable "region" {
  type    = string
  default = "us-east-1"
}

variable "cluster_name" {
  type    = string
  default = "tracksplitai-eks"
}

variable "cluster_version" {
  type    = string
  default = "1.30"
}

variable "azs" {
  type    = list(string)
  default = ["us-east-1a", "us-east-1b", "us-east-1c"]
}

variable "node_instance_types" {
  type    = list(string)
  default = ["t3.large"]
}

variable "node_desired_size" {
  type    = number
  default = 3
}

variable "node_min_size" {
  type    = number
  default = 3
}

variable "node_max_size" {
  type    = number
  default = 20
}

variable "eks_endpoint_public_access" {
  type        = bool
  default     = false
  description = "Whether the EKS API endpoint is reachable from the public internet. Default is private-only; CI deploys via a bastion or AWS-managed runner inside the VPC."
}

variable "eks_endpoint_public_access_cidrs" {
  type        = list(string)
  default     = []
  description = "If you must enable public access, restrict to these CIDRs (office IPs, GitHub Actions ranges, etc.)."
}

variable "domain_base" {
  type        = string
  default     = "tracksplitai.com"
  description = "Base domain for ingress hostnames. Override per environment (e.g. dev.tracksplitai.com)."
}
