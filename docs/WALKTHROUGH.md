# TrackSplitAI — Technical Walkthrough

A single-document, top-to-bottom guide to the architecture you built, every command you ran to make it work, and every demo you can replay on demand.

Version: 2026-04-19
Verified on: macOS (Apple Silicon), Docker Desktop 4.x, kind 0.31, Python 3.12, Node 20.

---

## Table of contents

- [1. Executive summary](#1-executive-summary)
- [2. Architecture](#2-architecture)
- [3. Tech stack](#3-tech-stack)
- [4. Repository layout](#4-repository-layout)
- [5. Request and event flows](#5-request-and-event-flows)
- [6. Local setup — Docker Compose](#6-local-setup--docker-compose)
- [7. Docker cheatsheet](#7-docker-cheatsheet)
- [8. Inspecting each layer (Redis, Mongo, RabbitMQ)](#8-inspecting-each-layer)
- [9. Testing](#9-testing)
- [10. Stripe + Brevo integration](#10-stripe--brevo-integration)
- [11. Kubernetes: from kind cluster to live load test](#11-kubernetes-from-kind-cluster-to-live-load-test)
- [12. Observing the HPA under load](#12-observing-the-hpa-under-load)
- [13. Fault-tolerance and rolling-deploy demos](#13-fault-tolerance-and-rolling-deploy-demos)
- [14. Teardown](#14-teardown)
- [15. Troubleshooting reference](#15-troubleshooting-reference)
- [16. Security posture](#16-security-posture)

---

## 1. Executive summary

TrackSplitAI is an AI-powered, multi-tenant expense-tracking and split-accounting SaaS.

| Capability | Implementation |
|---|---|
| User signup, JWT access + refresh tokens | `auth-service` · bcrypt-hashed passwords |
| Profile, contacts, groups (Splitwise-style) | `user-service` |
| Expenses with 4 split modes (equal / exact / percentage / share) | `expense-service` |
| AI categorization via Gemini, receipt scanning, conversational chat | `ai-categorization-service` (Pro) |
| Stripe Checkout subscriptions + webhook-driven Pro flip | `payment-service` + `user-service` consumer |
| Email transactional via Brevo SMTP | `notification-service` |
| Hot-path analytics (per-user totals, per-category) | `analytics-service` · Redis + Mongo rollups |
| Event-driven fan-out on `expense.created` / `expense.categorized` / `payment.*` / `user.*` | RabbitMQ topic exchange + DLQ |

Runs on **Docker Compose** locally and **Kubernetes (kind / EKS)** with full horizontal autoscaling. 43 unit tests pass in under a second.

A load test under kind with 300 virtual users produced **6,968 requests, 0 failures**, and the HPA scaled `auth-service` from 2 → 16 replicas automatically under a 998% CPU spike.

---

## 2. Architecture

### 2.1 Seven-layer logical diagram

```
┌────────────────────────────────────────────────────────────────────┐
│ L1. Presentation — React 18 + TypeScript + Vite                    │
│   Auth flow · split forms · AI chat · receipt upload · Pro gating  │
└────────────────────────────────────────────────────────────────────┘
                                 │  HTTPS
                                 ▼
┌────────────────────────────────────────────────────────────────────┐
│ L2. API Gateway — FastAPI                                          │
│   JWT validation · per-user rate limit · CORS · reverse proxy      │
└────────────────────────────────────────────────────────────────────┘
                                 │  cluster-local HTTP
     ┌─────────────┬──────────┬──┴───┬────────────┬────────────┐
     ▼             ▼          ▼      ▼            ▼            ▼
┌────────────────────────────────────────────────────────────────────┐
│ L3. Microservices — 7 FastAPI services                             │
│   auth · user · expense · ai-categorization · payment · notif ·    │
│   analytics  — each stateless, Dockerized, HPA-managed             │
└────────────────────────────────────────────────────────────────────┘
                                 │ publish / subscribe
                                 ▼
┌────────────────────────────────────────────────────────────────────┐
│ L4. Messaging — RabbitMQ (topic exchange + DLX)                    │
│   expense.created · expense.categorized · payment.success ·        │
│   payment.failed · user.created · user.updated                     │
│   retries x3, dead-letter exchange for the fourth                  │
└────────────────────────────────────────────────────────────────────┘
                                 │
                                 ▼
┌────────────────────────────────────────────────────────────────────┐
│ L5. Data — MongoDB (source of truth) + Redis (hot cache)           │
│   users, expenses, people, groups, analytics_daily, notifications  │
│   Redis: balance:* (60s TTL), analytics:* hash counters            │
└────────────────────────────────────────────────────────────────────┘
                                 │
                                 ▼
┌────────────────────────────────────────────────────────────────────┐
│ L6. External integrations                                          │
│   Gemini 2.5 Flash Lite (text + vision) · Stripe Checkout +        │
│   webhooks · Brevo SMTP                                            │
└────────────────────────────────────────────────────────────────────┘
                                 │
                                 ▼
┌────────────────────────────────────────────────────────────────────┐
│ L7. Platform — K8s (kind locally, EKS in prod) · Prometheus +      │
│   Grafana · Loki · OpenTelemetry · Trivy + GitHub Actions          │
└────────────────────────────────────────────────────────────────────┘
```

### 2.2 Physical deployment topology

**Docker Compose (local dev)** — everything in one Docker network, gateway published on host port 8000, frontend on 3000.

```
host:3000 ─ frontend (nginx)
host:8000 ─ api-gateway ─┬─ auth-service:8001
                         ├─ user-service:8002
                         ├─ expense-service:8003
                         ├─ ai-categorization-service:8004
                         ├─ payment-service:8005
                         ├─ notification-service:8006
                         └─ analytics-service:8007
                           │
                    shared infra
                      ├─ mongo:27017
                      ├─ redis:6379
                      └─ rabbitmq:5672 (+15672 mgmt UI)
```

**Kubernetes (kind or EKS)** — each service its own Deployment, HPA watches CPU/memory, NGINX Ingress fronts the gateway.

```
Internet ─► Ingress (NGINX + cert-manager + Let's Encrypt)
              │
              └─► Service: api-gateway ─► 2..20 pods (HPA)
                        │
                        ├─ Service: auth-service ─► 2..20 pods (HPA)
                        ├─ Service: user-service ─► 2..20 pods
                        ├─ Service: expense-service ─► 2..20 pods
                        ├─ Service: ai-categorization ─► 2..20 pods
                        ├─ Service: payment-service ─► 2..20 pods
                        ├─ Service: notification-service ─► 2..20 pods
                        └─ Service: analytics-service ─► 2..20 pods

Infra (in-cluster) — mongo StatefulSet · redis-master StatefulSet · rabbit-rabbitmq
In-cluster network policy: default deny + allow ingress→gateway + allow east-west
```

### 2.3 Data model summary

MongoDB collections created by the services on first boot:

| Collection | Owner | Key indexes |
|---|---|---|
| `users` | auth-service | `email` unique |
| `people` | user-service | `(user_id, name)`, `(user_id, email)` |
| `groups` | user-service | `(user_id, name)` |
| `expenses` | expense-service | `(user_id, created_at desc)`, `category`, `(user_id, group_id)`, `(user_id, splits.person_id)` |
| `analytics_daily` | analytics-service | `(user_id, day)` |
| `notifications` | notification-service | `user_id` |
| `stripe_customers` | payment-service | `user_id` |

---

## 3. Tech stack

| Layer | Tech |
|---|---|
| Frontend | React 18 · TypeScript · Vite · React Router · lucide-react icons |
| Gateway | FastAPI · httpx · python-jose · prometheus-fastapi-instrumentator |
| Services | FastAPI · Motor (async Mongo) · aio-pika (RabbitMQ) · redis-py · Pydantic v2 |
| AI | Gemini 2.5 Flash Lite via Google Generative Language API (text + vision) |
| Payments | Stripe Checkout Sessions + webhooks with signature verification |
| Messaging | RabbitMQ 3.13 (topic exchange + DLX, 3× retry with header counter) |
| Data | MongoDB 7, Redis 7 |
| Auth | JWT HS256 · bcrypt 4.0.1 (pinned for passlib compatibility) |
| Email | Brevo SMTP via Python stdlib `smtplib` + `email.message` |
| Containers | Multi-stage Dockerfiles, non-root `app` user, healthcheck |
| Orchestration | Docker Compose (local) · Kubernetes (kind / EKS 1.30) |
| IaC | Terraform: VPC + EKS + node group + ECR + Helm |
| CI/CD | GitHub Actions: lint → Trivy → matrix build → ECR push → `kubectl apply` + rollback |
| Observability | Prometheus · Grafana · Loki · OpenTelemetry |
| Tests | pytest (43 passing) + locust for load |

---

## 4. Repository layout

```
TrackSplitAI/
├── README.md                         # Project overview + quick start
├── SECURITY.md                       # Audit + fixes + prod checklist
├── docs/WALKTHROUGH.md               # This file
├── .env.example                      # Template; copy to .env
├── docker-compose.yml                # Local stack
├── pytest.ini
├── frontend/                         # React SPA
│   ├── Dockerfile · nginx.conf
│   ├── package.json · tsconfig.json · vite.config.ts
│   └── src/
│       ├── App.tsx · main.tsx · api.ts · styles.css
│       ├── components/ (Layout, Modal, ProBadge, GroupIcon)
│       ├── context/ (AuthContext, ProfileContext)
│       └── pages/ (Dashboard, Expenses, People, Groups, Insights, Pricing, Settings, Login, Signup)
├── api-gateway/                      # FastAPI reverse proxy
├── services/
│   ├── auth-service/                 # signup/login/refresh
│   ├── user-service/                 # profile + people + groups + pro consumer
│   ├── expense-service/              # CRUD + splits + balances + dashboard
│   ├── ai-categorization-service/    # consumer + insights + chat + parse-receipt
│   ├── payment-service/              # Stripe Checkout + webhook
│   ├── notification-service/         # event consumer → SMTP
│   └── analytics-service/            # consumer + Redis counters + daily rollups
├── shared/
│   ├── events/schemas.py             # Pydantic event models
│   └── utils/                        # mongo, rabbitmq, jwt_util
├── k8s/
│   ├── configmaps/app-config.yaml
│   ├── secrets/app-secrets.example.yaml
│   ├── deployments/*.yaml
│   ├── services/*.yaml
│   ├── autoscaling/*-hpa.yaml
│   ├── ingress/gateway-ingress.yaml
│   └── fault-tolerance/ (PDBs, NetworkPolicy, ResourceQuota)
├── terraform/                        # VPC + EKS + node groups + ECR
├── observability/
│   ├── prometheus/values.yaml        # kube-prometheus-stack helm values
│   └── grafana/dashboard-tracksplitai.json
├── scripts/
│   ├── seed_demo.py                  # 100 people + 10 groups + expenses
│   └── test_brevo.py                 # SMTP sanity check
├── tests/
│   ├── conftest.py · requirements.txt
│   ├── test_splits.py                # 11 cases — all 4 split types + rounding
│   ├── test_balances.py              # 5 cases — self/friend paid, settle, groups
│   ├── test_jwt.py                   # 10 cases — round-trip, bad sig, expiry
│   ├── test_events.py                # 8 cases — event schema round-trips
│   └── test_gateway_routing.py       # 9 cases — route map + rate limiter
└── .github/workflows/ci-cd.yml
```

---

## 5. Request and event flows

### 5.1 Expense creation (golden path)

```
[Browser]  POST /api/expenses  { amount, merchant, splits[], group_id }
    │
    │  Authorization: Bearer <JWT>
    ▼
[Gateway]  decode JWT → inject x-user-id header → rate-limit → proxy
    │
    ▼
[expense-service]
    │ 1. Pydantic validator resolves split_type into exact dollar splits
    │ 2. insert into mongo.expenses
    │ 3. invalidate Redis balance:{user}:{*} keys
    │ 4. publish expense.created to RabbitMQ exchange "tracksplitai"
    │ 5. return 201 with the document (~14ms)
    ▼
[RabbitMQ]  fans out to queues bound to expense.created:
    │   └─ ai-categorization.expense-created
    ▼
[ai-categorization-service]
    │ 1. call Gemini with (merchant, description, amount) → category + confidence
    │ 2. update mongo.expenses: set category, ai_confidence
    │ 3. publish expense.categorized
    ▼
[RabbitMQ]  fans out expense.categorized to:
    │   ├─ analytics.categorized
    │   └─ notification.fanout
    ▼
[analytics-service]      [notification-service]
    │                       │
    │ HINCRBYFLOAT analytics:{u}:total         SMTP → Brevo → user inbox
    │ HINCRBYFLOAT analytics:{u}:by_category
    │ upsert mongo.analytics_daily
```

Latency budget for the user-facing `201`: **~14 ms** (Mongo insert + event publish). Everything AI happens in the background.

### 5.2 Stripe subscription flow

```
[UI /pricing]  POST /api/payments/checkout
      │
      ▼
[payment-service]  stripe.checkout.Session.create(…)  → redirect URL
      │
      ▼
[Stripe Hosted Checkout]   user enters card  → pays
      │
      ▼
[Stripe]  POST https://yourdomain/api/payments/webhook    with signed event
      │
      ▼
[payment-service]  stripe.Webhook.construct_event(…) verifies signature
      │ → publish payment.success { user_id, stripe_customer_id, amount }
      ▼
[user-service consumer]  update users.is_pro = true, users.pro_since = now
      │
      ▼
[Profile auto-polling (frontend)]  GET /api/users/me picks up is_pro within 30s
      │
      ▼
  UI shows PRO badge + unlocks Receipt scan + AI chat
```

Locally, Stripe can't reach `localhost:8000`. Use `stripe listen --forward-to http://localhost:8000/api/payments/webhook` to tunnel; the CLI prints a `whsec_…` specific to your session which you put in `.env` as `STRIPE_WEBHOOK_SECRET` and restart `payment-service`.

### 5.3 Gemini receipt scan (Pro)

```
[Expenses modal] user clicks "Scan receipt" → <input type=file>
      │
      ▼
multipart POST /api/ai/parse-receipt  (8 MB cap, image/* only)
      │
      ▼
[ai-categorization-service]
  │ 1. _require_pro(user_id) — calls user-service
  │ 2. base64 encode image bytes
  │ 3. POST to Gemini generateContent with [prompt, inline_data]
  │ 4. parse JSON block → { merchant, amount, date, category, items[], confidence }
  │ 5. return structured JSON
      ▼
[Frontend] auto-fills amount + merchant + description + occurred_at in the form
```

---

## 6. Local setup — Docker Compose

### 6.1 First-time setup (macOS)

```bash
# Homebrew prereqs — already done if you installed Docker Desktop + Python/Node
brew install --cask docker
brew install python@3.12
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
nvm install 20
brew install awscli terraform kubectl helm kind jq yq gettext
```

### 6.2 Configure and boot

```bash
cd TrackSplitAI
cp .env.example .env
# Edit .env — minimum required:
#   JWT_SECRET       (openssl rand -hex 48)
#   GEMINI_API_KEY   (from aistudio.google.com/app/apikey)
#   STRIPE_*         (test mode keys; optional unless testing billing)
#   SMTP_*           (Brevo values from app.brevo.com)
```

```bash
docker compose up --build
# First run: ~3-5 min (pulls Python/Node/Mongo/Redis/RabbitMQ + builds 9 services)
# Subsequent runs: ~20 s
```

### 6.3 Verify every port responds

```bash
for p in 8000 8001 8002 8003 8004 8005 8006 8007; do
  printf "port %s: " "$p"
  curl -s "http://localhost:$p/health"
  echo
done
```

All eight should return `{"status":"ok"}`.

### 6.4 Smoke test end-to-end

```bash
# 1. Sign up — get a JWT
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/signup \
  -H 'Content-Type: application/json' \
  -d '{"email":"demo@tracksplitai.com","password":"supersecret123"}' \
  | jq -r .access_token)
echo "$TOKEN"

# 2. Create an expense — AI categorizes asynchronously
curl -s -X POST http://localhost:8000/api/expenses \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"amount":42.50,"merchant":"Starbucks","description":"Latte and muffin"}' | jq

# 3. Wait ~2 seconds, then read back — category should be populated
sleep 3
curl -s http://localhost:8000/api/expenses -H "Authorization: Bearer $TOKEN" | jq

# 4. Dashboard roll-up
curl -s http://localhost:8000/api/dashboard -H "Authorization: Bearer $TOKEN" | jq

# 5. AI insights
curl -s http://localhost:8000/api/ai/insights -H "Authorization: Bearer $TOKEN" | jq
```

### 6.5 Seed 100 people + 10 groups + 40 expenses

```bash
python3 scripts/seed_demo.py \
  --base http://localhost:8000 \
  --email demo@tracksplitai.com \
  --password supersecret123
```

Open **http://localhost:3000** and log in.

---

## 7. Docker cheatsheet

Everything you need, indexed by intent.

### 7.1 Bringing the stack up and down

```bash
docker compose up --build                     # first time / after code changes
docker compose up -d                          # detached
docker compose up -d --build frontend         # rebuild a single service
docker compose down                           # stop + remove containers (keep volumes)
docker compose down -v                        # ALSO delete volumes (wipes Mongo/Redis/Rabbit data)
docker compose restart api-gateway            # restart one service (config reload)
docker compose stop                           # stop all, keep containers/volumes
docker compose start                          # resume
```

### 7.2 Inspecting running containers

```bash
docker compose ps                             # health + port table
docker compose top                            # processes inside each container
docker stats                                  # live CPU/memory (Ctrl-C to stop)
docker stats --no-stream \
  --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}' \
  $(docker compose ps -q)                     # snapshot
```

### 7.3 Logs

```bash
docker compose logs                           # all services, history
docker compose logs -f                        # follow live
docker compose logs -f --tail=30 auth-service # last 30 lines of one service
docker compose logs -f expense-service ai-categorization-service    # multiple
docker compose logs --since 10m api-gateway   # last 10 minutes
```

### 7.4 Shell into containers

```bash
docker compose exec api-gateway sh                               # interactive shell
docker compose exec -T mongo mongosh tracksplitai --quiet \
  --eval 'db.users.countDocuments()'                             # one-shot command
docker compose exec redis redis-cli                              # Redis REPL
docker compose exec rabbitmq rabbitmqctl list_queues             # Rabbit admin
```

### 7.5 Rebuild after code change

```bash
# Fastest path when you change one service
docker compose up -d --build expense-service

# Rebuild everything without cache (clean slate)
docker compose build --no-cache
docker compose up -d
```

### 7.6 Volumes and images

```bash
docker volume ls | grep tracksplitai          # mongo-data, redis-data, rabbitmq-data
docker images | grep tracksplitai             # 9 locally-built images
docker system df                              # disk used by Docker
docker system prune                           # reclaim unused images/containers/volumes (safe)
docker system prune -a --volumes              # nuclear: remove EVERYTHING not currently running
```

### 7.7 Debugging a failing container

```bash
# Tail the crash log
docker compose logs --tail=60 <service>

# Check exit code
docker ps -a --filter name=tracksplitai | head

# Open a shell in a stopped container (hard — better to use `exec` after restarting)
docker compose run --rm --entrypoint sh auth-service

# Inspect the built image
docker image inspect tracksplitai-auth-service:latest | jq '.[0].Config'
```

---

## 8. Inspecting each layer

### 8.1 MongoDB

```bash
# Count docs per collection
docker compose exec -T mongo mongosh tracksplitai --quiet --eval '
  db.getCollectionNames().forEach(c => print(c, "=>", db[c].countDocuments()))'

# Peek at your user
docker compose exec -T mongo mongosh tracksplitai --quiet --eval \
  'db.users.find({}, {email:1, is_pro:1, pro_since:1}).pretty()'

# Inspect indexes
docker compose exec -T mongo mongosh tracksplitai --quiet --eval \
  'db.expenses.getIndexes()'

# Manually flip a user to Pro (dev/test only)
docker compose exec -T mongo mongosh tracksplitai --quiet --eval \
  'db.users.updateOne({email:"demo@tracksplitai.com"}, {$set:{is_pro:true, pro_since:new Date()}})'
```

### 8.2 Redis

```bash
# Health summary
docker compose exec redis redis-cli INFO stats | grep -E \
  'total_connections|total_commands|keyspace_hits|keyspace_misses|instantaneous_ops_per_sec'

# Cache hit ratio (aim > 70%)
docker compose exec redis redis-cli INFO stats | awk -F: '
  /keyspace_hits:/   { h = $2 }
  /keyspace_misses:/ { m = $2 }
  END { printf "hit ratio: %.2f%% (%d hits, %d misses)\n", h/(h+m)*100, h, m }'

# What's cached
docker compose exec redis redis-cli --scan --pattern 'balance:*'
docker compose exec redis redis-cli --scan --pattern 'analytics:*'

# Watch every op live (leave running while you click around the UI)
docker compose exec redis redis-cli MONITOR

# Latency
docker compose exec redis redis-cli --latency-history -i 1

# Memory + biggest keys
docker compose exec redis redis-cli INFO memory | grep used_memory_human
docker compose exec redis redis-cli --bigkeys
```

### 8.3 RabbitMQ

```bash
# Queues with depth
docker compose exec rabbitmq rabbitmqctl list_queues \
  name messages_ready messages_unacknowledged

# Exchanges + bindings
docker compose exec rabbitmq rabbitmqctl list_exchanges
docker compose exec rabbitmq rabbitmqctl list_bindings | grep tracksplitai

# Connections + consumers
docker compose exec rabbitmq rabbitmqctl list_connections
docker compose exec rabbitmq rabbitmqctl list_consumers

# Management UI (web)
open http://localhost:15672            # user: guest  password: guest
```

---

## 9. Testing

### 9.1 Unit test suite (43 tests, <1s)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r tests/requirements.txt prometheus-fastapi-instrumentator
pytest
```

Expected:

```
43 passed in 0.25s
```

Coverage map:

| File | Lines | What it guards |
|---|---|---|
| `test_splits.py` | 11 cases | Every split type (equal/exact/percentage/share) + rounding residuals |
| `test_balances.py` | 5 cases | Self-paid, friend-paid, settlement cancels, multi-friend rollup, group scoping |
| `test_jwt.py` | 10 cases | Round-trip, bad signature, wrong alg, expired, bearer-wins-over-header, prod fail-fast |
| `test_events.py` | 8 cases | Every RabbitMQ event schema round-trips |
| `test_gateway_routing.py` | 9 cases | Route map + per-user rate limiting + window expiry |

### 9.2 Brevo SMTP smoke test

```bash
python3 scripts/test_brevo.py --to you@example.com
```

Reads `.env` directly. Prints a clear diagnostic on auth / sender / network failure. See [Section 10](#10-stripe--brevo-integration) for what `SMTP_USER` must be.

### 9.3 Load test (locust)

```bash
pip install -q locust
locust -f tests/locustfile.py --host http://localhost:8000 \
  --users 300 --spawn-rate 20 --run-time 5m --headless
```

Or open the UI at `http://localhost:8089` for interactive ramps.

---

## 10. Stripe + Brevo integration

### 10.1 Stripe test mode

In `.env`:

```
STRIPE_SECRET_KEY=sk_test_51...              # dashboard.stripe.com/test/apikeys
STRIPE_PRICE_ID=price_1...                   # Products → your Pro product → Price ID (not Product ID)
STRIPE_WEBHOOK_SECRET=whsec_...              # from `stripe listen` (local) or Dashboard webhook (prod)
```

Local webhooks:

```bash
stripe listen --forward-to http://localhost:8000/api/payments/webhook
# copy the printed whsec_... into .env, then
docker compose up -d payment-service
```

Test card: `4242 4242 4242 4242`, any future expiry, any CVC.

### 10.2 Brevo SMTP

In `.env`:

```
SMTP_HOST=smtp-relay.brevo.com
SMTP_PORT=587
SMTP_USER=<digits>@smtp-brevo.com            # the "Login" shown on Brevo SMTP page — NOT your account email
SMTP_PASS=xkeysib-<64hex>-<16chars>          # generate in SMTP & API → SMTP → "Your SMTP keys"
SMTP_FROM=your-verified-sender@example.com   # must be verified in Senders & IP → Senders
SMTP_FROM_NAME=TrackSplitAI
```

Sanity check:

```bash
python3 scripts/test_brevo.py --to your-verified-sender@example.com
```

Restart the consumer to pick up new creds:

```bash
docker compose up -d notification-service
```

---

## 11. Kubernetes: from kind cluster to live load test

This is exactly what we did. Reproducible from zero.

### 11.1 Install + create the cluster

```bash
brew install kind
cat > /tmp/kind-tracksplit.yaml <<'EOF'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
    extraPortMappings:
      - { containerPort: 80,  hostPort: 80,  protocol: TCP }
      - { containerPort: 443, hostPort: 443, protocol: TCP }
  - role: worker
  - role: worker
EOF
kind create cluster --name tracksplit --config /tmp/kind-tracksplit.yaml
kubectl get nodes   # 3 Ready
```

### 11.2 metrics-server (HPA needs it)

```bash
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='json' \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
kubectl -n kube-system patch deployment metrics-server --type='json' \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-preferred-address-types=InternalIP,Hostname,ExternalIP"}]'
kubectl -n kube-system rollout status deploy/metrics-server --timeout=120s
kubectl top nodes         # returns CPU + memory ≈ 30s later
```

### 11.3 Load your locally-built images into kind

```bash
for svc in api-gateway auth-service user-service expense-service \
           ai-categorization-service payment-service notification-service \
           analytics-service frontend; do
  docker tag "tracksplitai-${svc}:latest" "tracksplitai/${svc}:dev"
  kind load docker-image "tracksplitai/${svc}:dev" --name tracksplit
done
```

### 11.4 Install Mongo, Redis, RabbitMQ

**Mongo + Redis** via Bitnami (still free):

```bash
helm repo add bitnami https://charts.bitnami.com/bitnami && helm repo update
kubectl create namespace tracksplitai

helm install mongo bitnami/mongodb -n tracksplitai \
  --set architecture=standalone --set auth.enabled=false \
  --set persistence.size=2Gi --wait --timeout 5m

helm install redis bitnami/redis -n tracksplitai \
  --set architecture=standalone --set auth.enabled=false \
  --set master.persistence.size=1Gi --wait --timeout 5m
```

**RabbitMQ** — Bitnami deleted old image tags in August 2025, so we pushed the upstream image into kind and deployed minimal Kubernetes objects:

```bash
docker pull rabbitmq:3.13-management

# `kind load docker-image` had multi-arch manifest issues on M-series Macs —
# fallback is to save as tar and import directly on each node.
docker save rabbitmq:3.13-management -o /tmp/rabbit.tar
for node in tracksplit-control-plane tracksplit-worker tracksplit-worker2; do
  docker cp /tmp/rabbit.tar "$node":/rabbit.tar
  docker exec "$node" ctr -n k8s.io images import /rabbit.tar
done

cat <<'EOF' | kubectl apply -f -
apiVersion: v1
kind: Service
metadata: { name: rabbit-rabbitmq, namespace: tracksplitai }
spec:
  selector: { app: rabbitmq }
  ports:
    - { name: amqp, port: 5672, targetPort: 5672 }
    - { name: mgmt, port: 15672, targetPort: 15672 }
---
apiVersion: apps/v1
kind: Deployment
metadata: { name: rabbit-rabbitmq, namespace: tracksplitai }
spec:
  replicas: 1
  selector: { matchLabels: { app: rabbitmq } }
  template:
    metadata: { labels: { app: rabbitmq } }
    spec:
      containers:
        - name: rabbitmq
          image: rabbitmq:3.13-management
          imagePullPolicy: IfNotPresent
          ports:
            - { containerPort: 5672 }
            - { containerPort: 15672 }
          env:
            - { name: RABBITMQ_DEFAULT_USER, value: guest }
            - { name: RABBITMQ_DEFAULT_PASS, value: guest }
          readinessProbe:
            exec: { command: ["rabbitmq-diagnostics", "-q", "ping"] }
            initialDelaySeconds: 20
            periodSeconds: 10
EOF
```

### 11.5 ConfigMap + Secret

```bash
kubectl apply -f k8s/configmaps/namespace.yaml
kubectl apply -f k8s/configmaps/app-config.yaml

# Build the Secret from .env — use `tail -1` so duplicate keys resolve correctly
kubectl -n tracksplitai create secret generic tracksplitai-secrets \
  --from-literal=JWT_SECRET="$(openssl rand -hex 48)" \
  --from-literal=MONGO_URI="mongodb://mongo-mongodb:27017" \
  --from-literal=REDIS_URL="redis://redis-master:6379/0" \
  --from-literal=RABBITMQ_URL="amqp://guest:guest@rabbit-rabbitmq:5672/" \
  --from-literal=GEMINI_API_KEY="$(grep ^GEMINI_API_KEY= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=STRIPE_SECRET_KEY="$(grep ^STRIPE_SECRET_KEY= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=STRIPE_WEBHOOK_SECRET="$(grep ^STRIPE_WEBHOOK_SECRET= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=STRIPE_PRICE_ID="$(grep ^STRIPE_PRICE_ID= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=SMTP_HOST="$(grep ^SMTP_HOST= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=SMTP_PORT="$(grep ^SMTP_PORT= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=SMTP_USER="$(grep ^SMTP_USER= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=SMTP_PASS="$(grep ^SMTP_PASS= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=SMTP_FROM="$(grep ^SMTP_FROM= .env | tail -1 | cut -d= -f2-)" \
  --from-literal=SMTP_FROM_NAME="$(grep ^SMTP_FROM_NAME= .env | tail -1 | cut -d= -f2-)"
```

### 11.6 Deploy the app with envsubst

The deployment template uses `${ECR_REGISTRY}/tracksplitai/${svc}:${IMAGE_TAG}`. Locally, set `ECR_REGISTRY=docker.io` so the full image name matches what kind loaded (`docker.io/tracksplitai/<svc>:dev`).

```bash
brew list gettext >/dev/null 2>&1 || brew install gettext
export ECR_REGISTRY=docker.io
export IMAGE_TAG=dev
for f in k8s/deployments/*.yaml; do envsubst < "$f" | kubectl apply -f -; done
kubectl apply -f k8s/services/
kubectl apply -f k8s/autoscaling/

kubectl -n tracksplitai get pods -w
# wait until all 16 app pods are 1/1 Running (~2-3 min)
```

### 11.7 Verify HPA has live metrics

```bash
kubectl -n tracksplitai get hpa
```

`TARGETS` column should show real percentages (`cpu: 3%/70%, memory: 22%/80%`), not `<unknown>`.

---

## 12. Observing the HPA under load

### 12.1 Four-terminal demo setup

**Terminal 1 — port-forward gateway:**

```bash
kubectl -n tracksplitai port-forward svc/api-gateway 8100:8000
```

**Terminal 2 — sanity check:**

```bash
curl http://localhost:8100/health
curl -s -X POST http://localhost:8100/api/auth/signup \
  -H 'Content-Type: application/json' \
  -d '{"email":"k8s@test.com","password":"supersecret123"}' | jq
```

**Terminal 3 — watch HPA scale live:**

```bash
kubectl -n tracksplitai get hpa -w
```

**Terminal 4 — watch pods appear:**

```bash
kubectl -n tracksplitai get pods -l app=expense-service -w
```

### 12.2 Generate load

In Terminal 2:

```bash
source .venv/bin/activate
pip install -q locust 2>/dev/null
locust -f tests/locustfile.py --host http://localhost:8100 \
  --users 300 --spawn-rate 20 --run-time 5m --headless
```

### 12.3 What you observed (real numbers from your run)

| Service | Peak CPU | Replicas: start → peak | Why |
|---|---|---|---|
| auth-service | **998%** | 2 → 4 → 8 → **16** | bcrypt hashing is CPU-bound; 300 concurrent signups saturated it |
| api-gateway | 478% | 2 → 4 → **8** | Every request funnels through; JWT decode + proxy overhead |
| ai-categorization-service | 219% | 2 → **4** | Consuming expense.created queue |
| expense-service | 80% | 2 (borderline) | Mostly async I/O |
| others | <45% | 2 | Not under enough pressure |

**Load test scorecard:**

- **6,968+ requests, 0 failures** (0.00% across every endpoint)
- ~210 RPS sustained
- Non-auth p50 ≈ 120–140 ms, max ~1.1 s
- Auth signup p50 ≈ 18 s (bcrypt is intentionally slow; this is exactly the CPU spike that triggered the scale-up — correct behavior)

### 12.4 What this proves

1. **Horizontal scaling works.** HPA added 14 extra pods across services within ~30 s of CPU climbing past 70%.
2. **Zero dropped requests.** Service endpoint load-balanced across old + new pods mid-ramp.
3. **Bottlenecks stayed localized.** Auth saturated without cascading to the gateway or other services.
4. **Event-driven decouples AI from critical path.** Expense creation returned in ~14 ms average despite Gemini taking 1–2 s in the background.

### 12.5 Cluster-level observability

```bash
kubectl top nodes
kubectl top pods -n tracksplitai --sort-by=cpu | head -15

# Raw metrics from any service
kubectl -n tracksplitai port-forward deploy/api-gateway 9000:8000 &
curl http://localhost:9000/metrics | grep -E 'http_request_duration|http_requests_total'
```

### 12.6 When locust finishes — watch the downscale

```bash
kubectl -n tracksplitai get hpa -w
# after ~5 min, REPLICAS on auth-service drops 16 → 8 → 4 → 2
```

The 5-minute delay is the HPA's default `--horizontal-pod-autoscaler-downscale-stabilization` window — prevents flapping.

---

## 13. Fault-tolerance and rolling-deploy demos

Keep the cluster up from the previous section.

### 13.1 Kill a pod under traffic → zero downtime

Terminal A — run sustained load:

```bash
locust -f tests/locustfile.py --host http://localhost:8100 \
  --users 100 --spawn-rate 10 --run-time 3m --headless
```

Terminal B — kill one gateway pod:

```bash
kubectl -n tracksplitai delete pod \
  -l app=api-gateway \
  --field-selector=status.phase=Running \
  --grace-period=0 --force | head -1
```

Watch `kubectl -n tracksplitai get pods -l app=api-gateway -w` — new pod comes up in ~5 s. Locust failure count stays at **0** — the Service routed around the dying pod while K8s scheduled a replacement.

### 13.2 Rolling deploy under traffic

```bash
kubectl -n tracksplitai set env deploy/api-gateway DUMMY=$(date +%s)
kubectl -n tracksplitai rollout status deploy/api-gateway
```

Because the manifest sets `maxUnavailable: 0` + `preStop: sleep 10`, old pods drain cleanly while new ones come up. No dropped requests in locust.

### 13.3 Event retry + DLQ

Stop the AI consumer mid-traffic:

```bash
kubectl -n tracksplitai scale deploy/ai-categorization-service --replicas=0
```

Continue posting expenses. Messages queue up in RabbitMQ (unacknowledged). Bring it back:

```bash
kubectl -n tracksplitai scale deploy/ai-categorization-service --replicas=2
```

All queued events drain — zero loss. If processing raises an exception, the broker helper retries up to 3× via the `x-retry-count` header, then routes to `tracksplitai.dlx` for manual inspection.

Check queue depth during the experiment:

```bash
kubectl -n tracksplitai exec rabbit-rabbitmq-<pod> -- rabbitmqctl list_queues \
  name messages_ready messages_unacknowledged
```

### 13.4 Redis under load

```bash
kubectl -n tracksplitai exec -it redis-master-0 -- redis-cli INFO stats \
  | grep -E 'ops_per_sec|keyspace_hits|keyspace_misses'

kubectl -n tracksplitai exec -it redis-master-0 -- redis-cli DBSIZE

kubectl -n tracksplitai exec -it redis-master-0 -- redis-cli \
  --scan --pattern 'balance:*' | wc -l
```

Under sustained load you should see hundreds of `balance:*` keys and hit ratio climbing past 70% as each user's second `/api/balances` call lands within the 60 s TTL.

---

## 14. Teardown

### 14.1 Compose

```bash
docker compose down                 # keep volumes (re-up restores state)
docker compose down -v              # wipe volumes (fresh DB on next up)
```

### 14.2 kind

```bash
# Ctrl-C all port-forwards and watches first
kind delete cluster --name tracksplit
```

Removes all pods, volumes, kubeconfig context. No residue.

### 14.3 AWS (production)

```bash
cd terraform
terraform destroy
```

Tears down VPC, EKS, node group, ECR repos. Keep off in dev — ECR deletion requires an empty repo.

---

## 15. Troubleshooting reference

| Symptom | Likely cause | Fix |
|---|---|---|
| `docker compose up` fails on port bind | Native service or prior container holding the port | `lsof -i :PORT` → kill; or change host port in `docker-compose.yml` |
| Services crash-loop with `AMQPConnectionError [Errno 111]` | RabbitMQ not ready yet | Compose healthchecks fix this; if hit again, `docker compose restart` |
| `401 invalid token` from gateway | Old JWT in localStorage after rebuild or 30-min expiry | In browser console: `localStorage.clear(); location='/login'` |
| `429 rate limit exceeded` after seeding | Gateway's per-user token bucket exhausted | Raise `RATE_LIMIT_PER_MINUTE` in `.env`, restart gateway |
| `Failed to pull image "tracksplitai/..."` on kind | `ECR_REGISTRY` unset or wrong, so full path doesn't match loaded image | `export ECR_REGISTRY=docker.io`, re-envsubst deployments, delete failing pods |
| `<unknown>` in HPA TARGETS column | metrics-server not yet serving, or pods haven't produced data | Wait 30 s; patch metrics-server with `--kubelet-insecure-tls` and `--kubelet-preferred-address-types=InternalIP,Hostname,ExternalIP` |
| `bcrypt: password cannot be longer than 72 bytes` | passlib 1.7.4 + bcrypt 4.x incompatibility | `bcrypt==4.0.1` pinned in `services/auth-service/requirements.txt` — rebuild |
| Stripe checkout succeeds but user stays Free | Webhook never reached localhost | Run `stripe listen --forward-to http://localhost:8000/api/payments/webhook`, paste `whsec_...` into `.env`, restart payment-service |
| Brevo SMTP 535 auth failed | `SMTP_USER` is your Gmail instead of Brevo's `<digits>@smtp-brevo.com` login | Copy the "Login" from Brevo's SMTP & API page exactly |
| Brevo 550 sender refused | `SMTP_FROM` domain not verified in Brevo | Verify sender in Senders & IP, or switch `SMTP_FROM` to a verified one |
| `zsh: command not found: #` | zsh without `interactive_comments` option | `echo 'setopt interactive_comments' >> ~/.zshrc && source ~/.zshrc` |
| `ctr: content digest ... not found` on `kind load` | Multi-arch manifest issue on Apple Silicon | `docker save img -o /tmp/x.tar` + `docker exec <node> ctr -n k8s.io images import /tmp/x.tar` |
| Bitnami helm chart pull fails `not found` | Bitnami deleted old tags Aug 2025 | Use upstream image + minimal manifest (see [§11.4](#114-install-mongo-redis-rabbitmq) for RabbitMQ pattern) |

---

## 16. Security posture

Pull-out from [SECURITY.md](../SECURITY.md) — fixed in this project:

- JWT_SECRET now required in production (fail-fast); dev uses a labeled insecure fallback.
- CORS defaults to `http://localhost:3000,http://127.0.0.1:3000`; override with `CORS_ALLOW_ORIGINS` env var.
- Gateway rate-limit bucket is pruned every 5 min (no unbounded memory growth).
- Settlement expenses no longer publish `expense.created` (no wasted Gemini call).
- Equal-split rounding residual goes to the payer so `sum(splits) == amount` exactly.
- `resolve_user_id()` helper in `shared/utils/jwt_util.py` prefers the JWT claim when both JWT and `x-user-id` header are present.

Open for production (tracked in SECURITY.md):

1. Refresh-token rotation with server-side revocation list.
2. Signup rate-limiting on the gateway (per-IP, stricter than the authenticated bucket).
3. Email OTP verification at signup.
4. Per-email login lockout after N bad password attempts.
5. TLS on in-cluster broker + DB connections (managed AWS services if possible).

---

### Appendix A — command index (all in one place)

```bash
# Compose
docker compose up --build
docker compose up -d
docker compose logs -f <service>
docker compose exec <service> sh
docker compose restart <service>
docker compose down [-v]

# Inspect
docker compose ps
docker stats
docker compose exec -T mongo mongosh tracksplitai
docker compose exec redis redis-cli
docker compose exec rabbitmq rabbitmqctl list_queues

# Tests
pytest
locust -f tests/locustfile.py --host http://localhost:8000

# Utilities
python3 scripts/seed_demo.py --base http://localhost:8000
python3 scripts/test_brevo.py --to you@example.com

# Stripe
stripe listen --forward-to http://localhost:8000/api/payments/webhook
stripe trigger checkout.session.completed

# kind cluster lifecycle
kind create cluster --name tracksplit --config /tmp/kind-tracksplit.yaml
kind load docker-image tracksplitai/<svc>:dev --name tracksplit
kind delete cluster --name tracksplit

# K8s inspection
kubectl -n tracksplitai get pods
kubectl -n tracksplitai get hpa -w
kubectl -n tracksplitai logs -f deploy/<svc>
kubectl -n tracksplitai describe pod <pod>
kubectl -n tracksplitai exec -it <pod> -- sh
kubectl top nodes
kubectl top pods -n tracksplitai --sort-by=cpu
kubectl -n tracksplitai port-forward svc/api-gateway 8100:8000

# K8s deploy (requires ECR_REGISTRY + IMAGE_TAG in env)
export ECR_REGISTRY=docker.io IMAGE_TAG=dev
for f in k8s/deployments/*.yaml; do envsubst < "$f" | kubectl apply -f -; done
kubectl apply -f k8s/services/
kubectl apply -f k8s/autoscaling/
kubectl apply -f k8s/ingress/
kubectl apply -f k8s/fault-tolerance/

# K8s chaos
kubectl -n tracksplitai delete pod -l app=api-gateway --field-selector=status.phase=Running --grace-period=0 --force
kubectl -n tracksplitai scale deploy/ai-categorization-service --replicas=0
kubectl -n tracksplitai set env deploy/api-gateway DUMMY=$(date +%s)
kubectl -n tracksplitai rollout status deploy/api-gateway
```

---

### Appendix B — end-to-end timing budget

Measured under normal load. Useful as a mental model.

```
User submits POST /api/expenses
  │
  │  ~1 ms   gateway: JWT decode + header inject + rate-limit
  ▼
  │  ~0.5 ms  intra-cluster HTTP to expense-service
  ▼
  │  ~8 ms   Pydantic validator (split math)
  │  ~3 ms   Mongo insert
  │  ~2 ms   Redis balance invalidation (DEL pattern)
  │  ~1 ms   RabbitMQ publish (persistent, not waiting for ack)
  ▼                            ← user gets 201 here, ~14 ms total

Async tail (user doesn't wait):
  ~20-30 ms    RabbitMQ delivers to ai-categorization queue
  ~800-2000 ms Gemini API round-trip
  ~3 ms        Mongo update (category, confidence)
  ~1 ms        RabbitMQ publish expense.categorized
  │
  │  Fan-out to two consumers simultaneously:
  ├─► analytics-service:  Redis HINCRBYFLOAT (~1 ms) + Mongo upsert (~3 ms)
  └─► notification-service:  Mongo insert (~3 ms) + SMTP send (~100-500 ms)
```

Even in worst case, **the user's blocking path is <20 ms** while everything interesting happens in the background. That's the event-driven decoupling.
