variable "aws_region" {
  type        = string
  default     = "ap-south-1"
  description = "AWS region. Bengaluru homes are closest to Mumbai by default."
}
variable "app_image" {
  type        = string
  default     = "public.ecr.aws/docker/library/node:22-alpine"
  description = "Built WiFi Yahan container URI in ECR. Use the default only for the ECR bootstrap step."
}
variable "power_automate_secret_arn" {
  type        = string
  default     = ""
  description = "Optional Secrets Manager ARN containing the Power Automate HTTP-trigger URL."
}
variable "redis_auth_token" {
  type      = string
  sensitive = true
  default   = ""
  description = "Optional Redis auth token. Leave blank to let Terraform generate one."
}
variable "environment_name" {
  type    = string
  default = "wifi-yahan"
}
