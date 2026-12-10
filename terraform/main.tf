data "aws_availability_zones" "available" { state = "available" }
data "aws_caller_identity" "current" {}
locals {
  name = var.environment_name
  azs  = slice(data.aws_availability_zones.available.names, 0, 2)
  app_port = 3000
  tags = { Project = "WiFi Yahan Nahi Aata", ManagedBy = "Terraform" }
}
resource "random_password" "redis" {
  count   = var.redis_auth_token == "" ? 1 : 0
  length  = 40
  special = false
}
locals { redis_token = var.redis_auth_token != "" ? var.redis_auth_token : random_password.redis[0].result }

resource "aws_vpc" "main" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags = merge(local.tags, { Name = "${local.name}-vpc" })
}
resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags = merge(local.tags, { Name = "${local.name}-igw" })
}
resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.42.${count.index + 1}.0/24"
  availability_zone       = local.azs[count.index]
  map_public_ip_on_launch = true
  tags = merge(local.tags, { Name = "${local.name}-public-${count.index + 1}" })
}
resource "aws_subnet" "private" {
  count             = 2
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.42.${count.index + 11}.0/24"
  availability_zone = local.azs[count.index]
  tags = merge(local.tags, { Name = "${local.name}-private-${count.index + 1}" })
}
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route { cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id }
  tags = merge(local.tags, { Name = "${local.name}-public" })
}
resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_s3_bucket" "plans" {
  bucket        = "${local.name}-plans-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
  force_destroy = false
  tags = local.tags
}
resource "aws_s3_bucket_versioning" "plans" {
  bucket = aws_s3_bucket.plans.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "plans" {
  bucket = aws_s3_bucket.plans.id
  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }
}
resource "aws_s3_bucket_public_access_block" "plans" {
  bucket                  = aws_s3_bucket.plans.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_security_group" "alb" {
  name_prefix = "${local.name}-alb-"
  description = "Public HTTP entry point"
  vpc_id      = aws_vpc.main.id
  ingress { from_port = 80
    to_port = 80
    protocol = "tcp"
    cidr_blocks = ["0.0.0.0/0"] }
  egress  { from_port = 0
    to_port = 0
    protocol = "-1"
    cidr_blocks = ["0.0.0.0/0"] }
  tags = local.tags
}
resource "aws_security_group" "app" {
  name_prefix = "${local.name}-app-"
  description = "Nest API from load balancer and outbound to Redis"
  vpc_id      = aws_vpc.main.id
  ingress { from_port = local.app_port
    to_port = local.app_port
    protocol = "tcp"
    security_groups = [aws_security_group.alb.id] }
  egress { from_port = 0
    to_port = 0
    protocol = "-1"
    cidr_blocks = ["0.0.0.0/0"] }
  tags = local.tags
}
resource "aws_security_group" "redis" {
  name_prefix = "${local.name}-redis-"
  description = "Redis accessible only by the application"
  vpc_id      = aws_vpc.main.id
  ingress { from_port = 6379
    to_port = 6379
    protocol = "tcp"
    security_groups = [aws_security_group.app.id] }
  egress { from_port = 0
    to_port = 0
    protocol = "-1"
    cidr_blocks = ["0.0.0.0/0"] }
  tags = local.tags
}
resource "aws_elasticache_subnet_group" "redis" {
  name       = "${local.name}-redis"
  subnet_ids = aws_subnet.private[*].id
  tags       = local.tags
}
resource "aws_elasticache_replication_group" "redis" {
  replication_group_id       = "${local.name}-cache"
  description                = "WiFi simulation cache"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = "cache.t4g.micro"
  num_cache_clusters         = 1
  port                       = 6379
  parameter_group_name       = "default.redis7"
  subnet_group_name          = aws_elasticache_subnet_group.redis.name
  security_group_ids         = [aws_security_group.redis.id]
  auth_token                 = local.redis_token
  transit_encryption_enabled = true
  at_rest_encryption_enabled = true
  automatic_failover_enabled = false
  tags                       = local.tags
}

resource "aws_lb" "app" {
  name               = "${local.name}-alb"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb.id]
  subnets            = aws_subnet.public[*].id
  tags = local.tags
}
resource "aws_lb_target_group" "app" {
  name        = "${local.name}-api"
  port        = local.app_port
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"
  health_check { path = "/health"
    matcher = "200"
    interval = 30
    timeout = 5
    healthy_threshold = 2
    unhealthy_threshold = 3 }
  tags = local.tags
}
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.app.arn
  port              = 80
  protocol          = "HTTP"
  default_action { type = "forward"
    target_group_arn = aws_lb_target_group.app.arn }
}

resource "aws_ecr_repository" "app" {
  name                 = local.name
  image_tag_mutability = "MUTABLE"
  image_scanning_configuration { scan_on_push = true }
  tags = local.tags
}
resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/${local.name}"
  retention_in_days = 30
  tags              = local.tags
}
resource "aws_iam_role" "execution" {
  name = "${local.name}-task-execution"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }] })
  tags = local.tags
}
resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}
resource "aws_iam_role" "task" {
  name = "${local.name}-task"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }] })
  tags = local.tags
}
resource "aws_iam_role_policy" "power_automate_secret" {
  count = var.power_automate_secret_arn == "" ? 0 : 1
  name  = "${local.name}-power-automate-secret"
  role  = aws_iam_role.execution.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = var.power_automate_secret_arn }] })
}
resource "aws_iam_role_policy" "plans" {
  name = "${local.name}-save-plans"
  role = aws_iam_role.task.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.plans.arn}/plans/*" }] })
}
resource "aws_ecs_cluster" "app" {
  name = local.name
  setting { name = "containerInsights"
    value = "enabled" }
  tags = local.tags
}
resource "aws_ecs_task_definition" "app" {
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name = "wifi-yahan", image = var.app_image, essential = true
    portMappings = [{ containerPort = local.app_port, protocol = "tcp" }]
    environment = [
      { name = "PORT", value = "3000" }, { name = "AWS_REGION", value = var.aws_region },
      { name = "AWS_PLANS_BUCKET", value = aws_s3_bucket.plans.bucket },
      { name = "REDIS_URL", value = "rediss://default:${local.redis_token}@${aws_elasticache_replication_group.redis.primary_endpoint_address}:6379" }
    ]
    secrets = var.power_automate_secret_arn == "" ? [] : [{ name = "POWER_AUTOMATE_WEBHOOK_URL", valueFrom = var.power_automate_secret_arn }]
    logConfiguration = { logDriver = "awslogs", options = { "awslogs-group" = aws_cloudwatch_log_group.app.name, "awslogs-region" = var.aws_region, "awslogs-stream-prefix" = "api" } }
    healthCheck = { command = ["CMD-SHELL", "node -e \"fetch('http://127.0.0.1:3000/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))\""], interval = 30, timeout = 5, retries = 3, startPeriod = 30 }
  }])
  depends_on = [aws_iam_role_policy_attachment.execution, aws_iam_role_policy.plans, aws_iam_role_policy.power_automate_secret]
  tags = local.tags
}
resource "aws_ecs_service" "app" {
  name            = local.name
  cluster         = aws_ecs_cluster.app.id
  task_definition = aws_ecs_task_definition.app.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  health_check_grace_period_seconds = 60
  network_configuration { subnets = aws_subnet.public[*].id
    security_groups = [aws_security_group.app.id]
    assign_public_ip = true }
  load_balancer { target_group_arn = aws_lb_target_group.app.arn
    container_name = "wifi-yahan"
    container_port = local.app_port }
  depends_on = [aws_lb_listener.http]
  tags = local.tags
}
resource "aws_prometheus_workspace" "app" {
  alias = local.name
  tags  = local.tags
}
