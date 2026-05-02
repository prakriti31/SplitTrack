# TrackSplitAI

Production-grade, multi-tenant expense tracking and splitting SaaS with AI categorization, conversational AI, and Stripe subscriptions.

Cloud-native on AWS EKS, event-driven via RabbitMQ, AI through the Gemini API, and subscription billing through Stripe Checkout + signed webhooks.

---

## Tech Stack

| Layer        | Tech                                                                     |
|--------------|--------------------------------------------------------------------------|
| Frontend     | React 18 · TypeScript · Vite · React Router · lazy-loaded routes · Error Boundary |
| Gateway      | FastAPI · httpx · python-jose · Redis-backed rate limiter · request-id tracing |
| Services     | FastAPI · Motor (async Mongo) · aio-pika (RabbitMQ) · Pydantic v2        |
| AI           | Gemini `gemini-2.5-flash-lite` with circuit breaker and prompt-injection guards |
| Payments     | Stripe Checkout · webhook signature verification · per-event idempotency |
| Messaging    | RabbitMQ topic exchange · DLX + bound DLQ · per-consumer-scoped event dedup · header-based retries |
| Data         | MongoDB 7 (auth-required) · Redis 7 (auth-required) · materialized balance snapshots |
| Container    | Docker (multi-stage, non-root, healthchecks, log rotation) · Docker Compose |
| Orchestration| Kubernetes 1.30 · HPA (CPU + queue-depth) · NGINX Ingress · cert-manager |
| Security     | refresh-token rotation + revocation · JWT `is_pro` claim · brute-force lockout · CSP/HSTS · `pod-security: restricted` |
| IaC          | Terraform (VPC, EKS, managed node group, ECR, Helm) with S3 backend + DynamoDB lock |
| CI/CD        | GitHub Actions (lint · ruff · pytest-cov ≥ 70% · Trivy MEDIUM+ · kubeconform · matrix build · push to ECR · EKS deploy) |
| Observability| Prometheus · Grafana · Loki · OpenTelemetry · request-id propagation     |
| Load testing | Locust                                                                    |

---

## 1. Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│ Presentation                                                     │
│   React + TypeScript SPA · JWT in localStorage · Stripe redirect │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│ API Gateway                                                      │
│   FastAPI · JWT validation · Redis rate limit · sec headers ·    │
│   per-IP signup/login limits · request-id propagation            │
└─────────────────────────────────────────────────────────────────┘
                              │
          ┌───────────┬───────┼────────┬────────────┬──────────┐
          ▼           ▼       ▼        ▼            ▼          ▼
┌─────────────────────────────────────────────────────────────────┐
│ Microservices (7 FastAPI services, all healthy-checked)          │
│   auth · user · expense · ai-categorization · payment ·          │
│   notification · analytics                                        │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│ Event Bus (RabbitMQ topic + DLX + DLQ)                           │
│   expense.created · expense.categorized · payment.success ·      │
│   payment.failed · user.created · user.updated ·                 │
│   notification.requested                                          │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│ Data                                                             │
│   MongoDB (primary) · Redis (rate limits, refresh-token jti,     │
│   pro cache, balance cache, dedup keys, hot counters)            │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│ External                                                         │
│   Gemini · Stripe · SMTP (Brevo / SES / SendGrid / Mailgun)      │
└─────────────────────────────────────────────────────────────────┘
```

---

## 2. Repository Layout

```
TrackSplitAI/
├── README.md · CONTRIBUTING.md · RUNBOOK.md · SECURITY.md
├── .env.example                     # Template env vars (real values in .env)
├── docker-compose.yml               # Local dev stack with auth-required infra
├── frontend/                        # React + TS SPA
├── api-gateway/                     # FastAPI gateway
├── services/
│   ├── auth-service/                # 8001 — signup/login/refresh/verify-email
│   ├── user-service/                # 8002 — profile · people · groups · audit
│   ├── expense-service/             # 8003 — CRUD · splits · settlements · balances
│   ├── ai-categorization-service/   # 8004 — Gemini consumer · chat · receipts
│   ├── payment-service/             # 8005 — Stripe Checkout + webhook
│   ├── notification-service/        # 8006 — multi-event consumer
│   └── analytics-service/           # 8007 — Redis hot counters + daily rollups
├── shared/
│   ├── events/schemas.py            # Pydantic event schemas
│   └── utils/                       # jwt, mongo, rabbitmq (with seen_event)
├── k8s/
│   ├── deployments/ services/ autoscaling/ ingress/
│   ├── configmaps/                  # ConfigMap + Namespace (PSS: restricted)
│   ├── fault-tolerance/             # PDB · NetworkPolicy · ResourceQuota
│   └── secrets/                     # example only — use ESO/SealedSecrets
├── terraform/                       # AWS EKS IaC (S3 backend + dynamodb lock)
├── observability/                   # Prometheus values · Grafana dashboard
├── tests/                           # 44 hermetic unit tests + Locust profile
└── .github/workflows/ci-cd.yml      # lint → cov → trivy → kubeconform → build → push → deploy
```

---

## 3. Quick Start (local)

### 3.1 Configure env

```bash
cp .env.example .env
```

Edit `.env` and fill **at minimum**:

| Var | How to set |
|---|---|
| `JWT_SECRET` | `openssl rand -base64 48` |
| `MONGO_PASSWORD` / `REDIS_PASSWORD` / `RABBITMQ_PASSWORD` | `openssl rand -base64 24` each |
| `MONGO_URI` / `REDIS_URL` / `RABBITMQ_URL` | embed the matching password |
| `GEMINI_API_KEY` | https://aistudio.google.com/apikey (optional — categorization falls back to "Other" without it) |
| `STRIPE_SECRET_KEY` / `STRIPE_PRICE_ID` | https://dashboard.stripe.com/test/apikeys (optional) |
| `STRIPE_WEBHOOK_SECRET` | from `stripe listen` output (see §3.4) |
| `SMTP_*` | optional — emails fall to dry-run logs without it |

### 3.2 Bring up the stack

```bash
docker compose --env-file .env up -d --build
```

The `--env-file .env` is required — Docker Desktop on macOS doesn't always auto-load `.env` for top-level interpolation.

### 3.3 Verify

```bash
docker compose --env-file .env ps
curl -s http://localhost:8000/health        # gateway, deep
for p in 8001 8002 8003 8004 8005 8006 8007; do
  echo ":$p $(curl -s http://localhost:$p/health)"
done
```

| URL | What |
|---|---|
| http://localhost:3000 | Frontend (React) |
| http://localhost:8000/docs | Gateway OpenAPI / Swagger |
| http://localhost:8000/health | Gateway deep health |
| http://localhost:15672 | RabbitMQ UI (`RABBITMQ_USER` / `RABBITMQ_PASSWORD`) |
| http://localhost:8000/metrics | Prometheus metrics |

### 3.4 Stripe webhooks for local dev

Stripe Checkout runs on the public internet, so it can't reach `http://localhost:8005` directly. Use the Stripe CLI to forward events:

```bash
brew install stripe/stripe-cli/stripe
stripe login
stripe listen --forward-to http://localhost:8000/api/payments/webhook
```

It prints a `whsec_…` value — paste that into `STRIPE_WEBHOOK_SECRET` in `.env`, then:

```bash
docker compose --env-file .env up -d --force-recreate payment-service
```

Pay with test card `4242 4242 4242 4242` + any future expiry + any CVV. You should see in the three terminals: stripe CLI delivering events → payment-service `200 OK` → user-service `INFO upgraded user=… to Pro`.

### 3.5 Stop / reset

```bash
docker compose --env-file .env down       # stop, keep data
docker compose --env-file .env down -v    # also wipe volumes — required when changing infra credentials in .env
```

### 3.6 Run unit tests (no Docker)

```bash
PYTHONPATH=. pytest tests -q
```

44 hermetic tests covering JWT, splits, balances, gateway routing/rate-limit, and event schemas.

---

## 4. Frontend (React + TypeScript)

| Route             | Page                                                    |
|-------------------|---------------------------------------------------------|
| `/login`          | Email + password sign-in (with retries on 5xx)          |
| `/signup`         | Account creation; emits user.created + verify-email     |
| `/verify-email`   | Confirms email-verification token from email link       |
| `/`               | Dashboard: totals, top categories, recent expenses      |
| `/expenses`       | CRUD + filter + AI-confidence display                   |
| `/insights`       | Free Gemini insights + Pro chat + receipt parsing       |
| `/people`         | People (Splitwise-style contacts, prefix search)        |
| `/groups`         | Groups + group balances                                 |
| `/pricing`        | Tiers + Stripe Checkout redirect                        |
| `/settings`       | Profile edit + plan + Pro-since date                    |

- All routes are lazy-loaded; the initial bundle is small.
- Top-level `<ErrorBoundary>` catches render failures with a recover-by-reload UI.
- `api.ts` does retries with exponential backoff on idempotent methods + 5xx, maps status codes to user-friendly messages.
- `nginx.conf` ships `Content-Security-Policy`, `Strict-Transport-Security`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`.

---

## 5. Microservices

| # | Service                                                                | Port | Publishes                              | Consumes (queue → keys)                                     |
|---|------------------------------------------------------------------------|------|----------------------------------------|-------------------------------------------------------------|
| 1 | [auth-service](services/auth-service/app/main.py)                      | 8001 | `user.created`, `notification.requested` | —                                                         |
| 2 | [user-service](services/user-service/app/main.py)                      | 8002 | `user.updated`                         | `user-service.payments` ← payment.success / payment.failed |
| 3 | [expense-service](services/expense-service/app/main.py)                | 8003 | `expense.created` (with `is_settlement` flag) | —                                                       |
| 4 | [ai-categorization-service](services/ai-categorization-service/app/main.py) | 8004 | `expense.categorized`             | `ai-categorization.expense-created` ← expense.created      |
| 5 | [payment-service](services/payment-service/app/main.py)                | 8005 | `payment.success`, `payment.failed`    | —                                                          |
| 6 | [notification-service](services/notification-service/app/main.py)      | 8006 | —                                      | `notification.fanout` ← all user-facing events             |
| 7 | [analytics-service](services/analytics-service/app/main.py)            | 8007 | —                                      | `analytics.categorized` ← expense.categorized              |

Event schemas live in [shared/events/schemas.py](shared/events/schemas.py). Broker helpers (publish/consume + DLQ + retry + per-queue `seen_event` dedup) in [shared/utils/rabbitmq.py](shared/utils/rabbitmq.py).

---

## 6. End-to-end flow (expense → AI → analytics → email)

1. User POSTs `/api/expenses` (gateway: JWT validated, Redis rate limit, `Idempotency-Key` honored).
2. Gateway forwards to expense-service with `x-user-id`, `x-user-role`, `x-user-is-pro`, `x-request-id`.
3. expense-service inserts the expense, **incrementally updates the `expense_balances` snapshot** (so `/api/balances` is O(1)), publishes `expense.created` (carries `is_settlement` flag).
4. ai-categorization-service consumes (per-queue dedup via `seen_event`), calls Gemini (circuit-breaker protected), writes back the category, publishes `expense.categorized`.
5. analytics-service consumes; uses `analytics_applied._id = event_id` upsert so redeliveries can never double-count daily rollups.
6. notification-service consumes; SMTP failures increment `notification_smtp_failures_total` counter and are stored in `notification_failures` for replay.
7. Frontend polls `/api/dashboard` and `/api/users/me` every 30s.

Failed handlers retry up to `RABBITMQ_MAX_RETRIES` via header-counted redelivery; after that messages land in `tracksplitai.dlq` for inspection. Watch depth in RabbitMQ UI.

---

## 7. Authentication & Pro flow

- **Signup / login** issue an access token (30 min) + refresh token (30 d). Refresh tokens are tracked by `jti` in Redis; **rotation invalidates the previous jti on every refresh**, and reuse-detection nukes the entire family.
- **Brute-force lockout**: 5 wrong passwords inside 15 min locks the account for 15 min.
- **Email verification**: signup mints a 24h token, mailed via `notification.requested` → `verify_email` template. Set `REQUIRE_EMAIL_VERIFICATION=true` to enforce on login.
- **Stripe**: `/api/payments/checkout` creates a session with `metadata.user_id`. The webhook handler dedupes on Stripe `event.id` (`stripe_webhook_events._id`) and publishes `payment.success` only when metadata carries a `user_id`.
- **Pro propagation**: payment.success → user-service flips `is_pro=true` and writes `audit_log` entry. Frontend polls `/api/users/me` every 30s, so the badge appears within 30s. AI service reads the gateway-set `x-user-is-pro` header (fast path) but **always falls back to the live Redis/user-service check when the header says false**, so a user who just paid doesn't have to log out before using Pro features.

---

## 8. Production deploy (AWS EKS)

```bash
cd terraform
terraform init       # uses S3 backend + DynamoDB lock — bootstrap once
terraform apply

aws eks update-kubeconfig --name tracksplitai-eks --region us-east-1

kubectl apply -f k8s/configmaps/
kubectl apply -f k8s/secrets/                 # use ESO/SealedSecrets, never raw apply
export ECR_REGISTRY=$(terraform -chdir=terraform output -raw ecr_registry)
export IMAGE_TAG=v1
export API_HOST=api.example.com
export APP_HOST=app.example.com
for f in k8s/deployments/*.yaml; do envsubst < "$f" | kubectl apply -f -; done
kubectl apply -f k8s/services/
kubectl apply -f k8s/autoscaling/
kubectl apply -f k8s/fault-tolerance/
for f in k8s/ingress/*.yaml; do envsubst < "$f" | kubectl apply -f -; done
```

The CI/CD pipeline does this automatically on push to `main` (with auto-rollback on probe failure).

---

## 9. Security

See [SECURITY.md](SECURITY.md) for the threat model. Highlights:

- JWT (HS256) with mandatory `JWT_SECRET` in production (process refuses to start otherwise).
- Refresh-token jti rotation + reuse detection.
- Per-IP rate limits on `/api/auth/signup` and `/api/auth/login` plus per-user limits on the rest.
- Brute-force account lockout.
- RabbitMQ + Mongo + Redis all run with required credentials in dev too.
- Gateway emits `HSTS`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex` by default.
- Frontend nginx.conf adds CSP, restricts script sources to self + Stripe.
- Stripe webhook signature verification + per-`event.id` idempotency.
- Pods: `runAsNonRoot`, `readOnlyRootFilesystem`, `drop ALL` capabilities, `seccompProfile: RuntimeDefault`.
- Namespace label `pod-security.kubernetes.io/enforce: restricted`.
- TLS at NGINX Ingress via cert-manager (Let's Encrypt prod issuer).
- Trivy scans on filesystem, config, and built images at MEDIUM+ severity in CI.
- AWS Backup plan + EKS audit logs enabled in Terraform.

---

## 10. Observability

- **Metrics**: every service exposes `/metrics` via `prometheus-fastapi-instrumentator`.
- **Custom counters**: `notification_smtp_failures_total{reason=...}`, `notification_smtp_sent_total{template=...}`.
- **Scrape**: [observability/prometheus/values.yaml](observability/prometheus/values.yaml) (kube-prometheus-stack). Grafana admin password is now pulled from the `grafana-admin` secret instead of the literal "admin".
- **Dashboard**: [observability/grafana/dashboard-tracksplitai.json](observability/grafana/dashboard-tracksplitai.json).
- **Tracing**: every HTTP and AMQP message carries an `x-request-id` (gateway-generated, propagated through service calls AND RabbitMQ headers) for end-to-end correlation. OTLP exporter env-wired.
- **Logs**: structured Python logging to stdout; Loki + promtail/fluent-bit on the cluster.
- **HPA**: ai-categorization-service scales on RabbitMQ queue depth via Prometheus Adapter (external metric), in addition to CPU/memory.

---

## 11. CI/CD

[.github/workflows/ci-cd.yml](.github/workflows/ci-cd.yml):

1. **lint-test**: ruff + `pytest --cov-fail-under=70` (matrix over every service).
2. **security-scan**: Trivy fs (MEDIUM+) + Trivy config (HIGH+).
3. **manifest-validate**: kubeconform against all k8s manifests + kubesec scan of deployments.
4. **build-push**: 9 images via buildx → ECR (immutable tags), each scanned with Trivy image scan.
5. **deploy**: `aws eks update-kubeconfig`, `envsubst` on deployments + ingress, `kubectl apply` everything else, rollout wait.
6. **Auto-rollback** on any failure.

GitHub secrets required: `AWS_ACCOUNT_ID`, `API_HOST`, `APP_HOST` plus an OIDC trust policy for the `github-oidc-deployer` IAM role.

---

## 12. Load testing

```bash
pip install locust
locust -f tests/locustfile.py --host http://localhost:8000
# open http://localhost:8089 and ramp users
```

Profile mix: 3× create, 5× list, 2× insights, 2× summary.

---

## 13. Operating notes

- **Changing infra creds in `.env`** (Mongo/Redis/RabbitMQ user or password) requires `docker compose --env-file .env down -v` first — credentials are baked into the data volume on first boot.
- **Common port conflict on macOS**: Homebrew's `mongodb-community` and `redis` LaunchAgents auto-start on login. Stop them with `brew services stop mongodb-community@8.0` / `brew services stop redis` before running the stack.
- **Memory rebuild after code edits**: `docker compose --env-file .env up -d --build <service>`.
- See [RUNBOOK.md](RUNBOOK.md) for incident playbooks (DLQ depth, broken deploy, refresh-token leak, Stripe replay flood, MongoDB primary down).
- See [CONTRIBUTING.md](CONTRIBUTING.md) for the PR checklist and architecture rules.

---

## 14. Roadmap

- **Service mesh / mTLS** — install Linkerd or Istio; today east-west is plaintext.
- **External Secrets Operator** integration so `k8s/secrets/` is generated, not committed.
- **MongoDB Atlas** (or DocumentDB) replicaset with PITR — single-container Mongo is fine for dev only.
- **End-to-end tests** (Playwright) for signup → pay → AI insights flow.
- **Egress SNI allowlist** via Envoy/squid (today: 443/TCP open to public IPs for Gemini/Stripe/SMTP).
- **Multi-tenancy**: `tenant_id` filter in every Mongo query (currently single-tenant).
- **Feature flag service** + A/B experiments.

---

## License

Proprietary — internal use only unless explicitly re-licensed.
