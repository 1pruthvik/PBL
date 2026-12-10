# WiFi Yahan Nahi Aata

**Find the router's sweet spot before you buy another gadget.** This full-stack home Wi-Fi planner lets you pick a 1 BHK, 2 BHK, or two-floor home; explore it in 3D; drag the router and the spots you use; compare estimated coverage; and ask the optimizer for a better position.

> **Model honesty:** the coloured floor is a simplified planning estimate, not a live Wi-Fi scan, a speed test, or a promise of real-world performance. Construction, doors, furniture, antenna orientation, neighbours, and router/client hardware all affect actual signal.

## The requested stack, used end to end

| Technology | Its real job in this project |
|---|---|
| **Angular** | Responsive planner UI, preset selection, room/spot controls, plan save workflow, and API calls. |
| **Three.js** | Editable 3D house, orbit/zoom, draggable router and use-spots, walls/floors, and coloured RSSI sample tiles. |
| **Nest.js** | REST API for presets, signal calculations, best-spot search, plan storage, health, and Power Automate events. |
| **Redis** | 90-second cache for identical simulation requests; plan cache for fast reads. Redis is optional in local mode and enabled by the AWS deployment. |
| **AWS** | ECS/Fargate for the app, an ALB, ECR, encrypted S3/versioned plan storage, private ElastiCache Redis, CloudWatch logs, IAM, and an Amazon Managed Prometheus workspace. |
| **Terraform** | Provisions the VPC, public/private subnets, network/security groups, ALB, ECS, ECR, S3, Redis, IAM roles, logs, and Prometheus workspace repeatably. |
| **Power Automate** | Optional server-side HTTP-trigger event after a recommendation; route the recommended layout, signal gain, and coverage summary to a personal email or Teams flow. |
| **Prometheus** | `prom-client` instruments process health, simulation counts and latency, cache hits/misses, and placement recommendations at `GET /metrics`. A scrape config and AWS Managed Prometheus workspace are included. |

No simulator/CDN runtime is required: Angular bundles Three.js locally, and API URLs are relative. In local development the Angular dev server proxies `/api`, `/metrics`, and `/health` to Nest.

## Try it locally

Requirements: Node.js 22 (Angular 20 requires a recent Node release) and npm. Redis and AWS are optional for local use.

```bash
npm install
```

Run the API and Angular app in **two terminals**:

```bash
npm run start:api
```

```bash
npm run start:frontend
```

Open `http://localhost:4200`. The API listens on port `3000`; set `PORT` to override it. For a production build, `npm run build` builds Angular and Nest, and `npm run start:api:prod` serves the built Angular app and API from port 3000.

### What you can do

- Choose **1 BHK**, **2 BHK**, or **2 floors**. The duplex has a ground and first floor with a floor switch.
- Drag the router or any work/study/TV marker in the open-top 3D model; drag the background to orbit, and scroll to zoom.
- Add, move, and remove the spots that matter. Click a floor to quickly add a work-call marker.
- Toggle **2.4 GHz / 5 GHz**; estimates change with frequency-dependent path loss and wall attenuation.
- Read named spot signal, estimated good-coverage percentage, and room-by-room strength estimates as the model updates.
- Press **Find my best spot**. The Nest optimizer searches candidate positions in walkable rooms, prioritizes the weakest marked spot, and updates the 3D router location.
- Save the plan. It persists in the current browser and is also sent to the API; when configured, Nest writes it to S3 and caches it in Redis.

## API

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/health` | API liveness and whether optional Redis/S3 services are configured. |
| `GET` | `/api/layouts` | Three editable demonstration home presets. |
| `POST` | `/api/simulate` | Returns grid RSSI estimates, whole-home coverage, weakest cell, and marked-spot readings. |
| `POST` | `/api/optimize` | Searches candidate locations and returns a recommended point and predicted signal improvement. |
| `PUT` / `GET` | `/api/plans/:id` | Save/load the plan using Redis and S3 when configured; local-process fallback otherwise. |
| `POST` | `/api/workflow/recommendation` | Posts a recommendation event to a configured Power Automate HTTP trigger; safely no-ops when unconfigured. |
| `GET` | `/metrics` | Prometheus exposition format. |

The model uses a log-distance indoor path-loss estimate (`-38 dBm` reference at 1 m with a frequency-specific exponent), approximate wall losses (drywall 4 dB, brick 10 dB, concrete 16 dB), and an inter-floor penalty. The best-spot objective gives the weakest marked spot the highest weight, then considers average marked-spot RSSI, the lower tail of the home's grid, and good-signal coverage. These are transparent heuristics, not full electromagnetic ray tracing.

## Redis / AWS

Without `REDIS_URL`, the API still runs but computes simulations uncached. For local Redis, set `REDIS_URL=redis://localhost:6379`. Plan writes also use an in-memory fallback when no S3 bucket is configured. In production the AWS resources use TLS Redis (`rediss://`), an app-only Redis security group, S3 server-side encryption, bucket versioning, and a task role scoped to the plans prefix.

Build and push the image after first applying Terraform to create the ECR repository. Configure AWS credentials for the AWS CLI/Terraform in your environment; do not paste credentials into this repo or chat.

```bash
cd terraform
terraform init
terraform apply -target=aws_ecr_repository.app
```

Use the output repository URL to authenticate Docker to ECR with the normal AWS CLI login flow, then build and push the app image from the repository root. Apply the complete infrastructure with the pushed image URI:

```bash
terraform apply -var='app_image=<ECR repository URL>:latest'
```

The temporary default image exists only to allow creation of the ECR repository during that first targeted bootstrap; do not apply the full infrastructure with the default image. Required inputs and outputs:

- `app_image` — full ECR image URI (required).
- `aws_region` — defaults to `ap-south-1` for Bengaluru, but can be changed.
- `power_automate_secret_arn` — optional Secrets Manager ARN whose value is the flow URL. Terraform grants the **task execution role** access only to that secret.
- `redis_auth_token` — optional; Terraform can generate one. Protect Terraform state because Redis credentials are sensitive infrastructure data.
- Outputs include the ALB URL, ECR repository, plan bucket, private Redis endpoint, and Amazon Managed Prometheus workspace/remote-write URL.

The Terraform plan provisions real AWS resources that can incur charges (ALB, Fargate, ElastiCache, and monitoring). Review `terraform plan`, AWS pricing, and destroy resources you no longer need. HTTPS/custom domain and a production authentication/authorization layer are not included in this demo deployment.

## Power Automate

See [`power-automate/README.md`](power-automate/README.md) for the flow trigger schema and setup. For local development, set `POWER_AUTOMATE_WEBHOOK_URL` only in the API process environment. In AWS, store the flow URL in Secrets Manager and pass its ARN as `power_automate_secret_arn`. The URL is never embedded in Angular. The integration is optional; simulation works without a flow.

## Prometheus

Start a local Prometheus server with [`prometheus.yml`](prometheus.yml) and the API running on port 3000; it scrapes `/metrics` every 15 seconds. The app exports:

- `wifi_yahan_simulations_total{source}` and `wifi_yahan_simulation_duration_seconds{source}`
- `wifi_yahan_cache_lookups_total{result}` (hit, miss, or unavailable)
- `wifi_yahan_recommendations_total{outcome}`
- Node process/runtime metrics with the `wifi_yahan_` prefix

For Amazon Managed Prometheus, configure a Prometheus scraper in your AWS environment to scrape the app's private endpoint and use the workspace remote-write URL. Use AWS SigV4 with an appropriately scoped IAM role; the workspace is provisioned by Terraform, but a scraper/remote-write agent is intentionally deployed in your AWS monitoring environment rather than exposed as a public app service.

## Validation

```bash
npm run build
npm test
```

The API integration tests cover health and presets, signal simulation, optimization bounds, saved-plan behavior, Prometheus formatting, and the optional Power Automate no-op. The image can be run with Docker after building via `docker build -t wifi-yahan .`.

## Related open-source work checked

These projects solve adjacent versions of the problem and are useful product/algorithm references. The linked descriptions are repository documentation, not independent validation of accuracy.

- [beambomb/WiFi-Simulator](https://github.com/beambomb/WiFi-Simulator) — 3D/CAD-oriented indoor simulator with walls, emitters, and telemetry; its documented stack/model scope is more engineering-heavy than a home-first planner.
- [ProfessorQuantumUniverse/wifi-sim](https://github.com/ProfessorQuantumUniverse/wifi-sim) — browser-based, physics-oriented floorplan simulator; notably deeper propagation ambitions, but a 2D workflow.
- [roscore/wifi-sim](https://github.com/roscore/wifi-sim) — offline home planner with material-tagged walls, heatmaps, and a placement suggestion; compact and privacy-friendly, but primarily 2D.
- [itsfuad/wifi-planner](https://github.com/itsfuad/wifi-planner) — floor-plan editing and material-aware coverage, but the project documents the propagation as 2D.

**What they already do well:** wall-aware coverage and optimization are not new; some rivals offer more complete floor-plan editing, offline operation, calibration, or more detailed propagation physics. **What this prototype emphasizes:** accessible 1/2 BHK and duplex presets, the requested Angular + Three.js + Nest full stack, a very legible open-top 3D view, and cloud/automation/monitoring integration. It is a practical product prototype, not a claim to outperform physics-grade RF planning tools.
