output "application_url" { value = "http://${aws_lb.app.dns_name}" }
output "ecr_repository_url" { value = aws_ecr_repository.app.repository_url }
output "plans_bucket" { value = aws_s3_bucket.plans.bucket }
output "redis_endpoint" { value = aws_elasticache_replication_group.redis.primary_endpoint_address }
output "prometheus_workspace_id" { value = aws_prometheus_workspace.app.id }
output "prometheus_remote_write_url" { value = "${aws_prometheus_workspace.app.prometheus_endpoint}/api/v1/remote_write" }
