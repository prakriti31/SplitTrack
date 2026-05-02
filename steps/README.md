# TrackSplitAI — step-by-step build & run playbook (macOS)

Operator playbook, tailored for **macOS** (Apple Silicon or Intel). Follow top-to-bottom for a first-time setup or jump to a section. Every step is idempotent — re-running it is safe.

---

## Table of contents

- [Step 0 — Install every prerequisite](#step-0--install-every-prerequisite)
- [Step 1 — Clone & configure](#step-1--clone--configure)
- [Step 2 — Run the full stack locally](#step-2--run-the-full-stack-locally)
- [Step 3 — End-to-end smoke test](#step-3--end-to-end-smoke-test)
- [Step 4 — Run Kubernetes locally (Docker Desktop / kind / minikube)](#step-4--run-kubernetes-locally)
- [Step 5 — Install cluster-wide tooling (ingress, cert-manager, ESO, autoscaler)](#step-5--install-cluster-wide-tooling)
- [Step 6 — Install data & messaging infra in-cluster (Mongo, Redis, RabbitMQ)](#step-6--install-data--messaging-infra-in-cluster)
- [Step 7 — Install observability (Prometheus, Grafana, Loki, OpenTelemetry)](#step-7--install-observability)
- [Step 8 — Provision AWS infrastructure (Terraform)](#step-8--provision-aws-infrastructure-terraform)
- [Step 9 — Configure kubectl + push images to ECR](#step-9--configure-kubectl--push-images-to-ecr)
- [Step 10 — Deploy TrackSplitAI to EKS](#step-10--deploy-tracksplitai-to-eks)
- [Step 11 — DNS + TLS (cert-manager)](#step-11--dns--tls-cert-manager)
- [Step 12 — Wire up CI/CD (GitHub Actions + OIDC)](#step-12--wire-up-cicd-github-actions--oidc)
- [Step 13 — Load testing](#step-13--load-testing)
- [Step 14 — Add a new microservice](#step-14--add-a-new-microservice)
- [Step 15 — Common operations cheatsheet](#step-15--common-operations-cheatsheet)
- [Step 16 — Teardown](#step-16--teardown)
- [Troubleshooting](#troubleshooting)

---

## Step 0 — Install every prerequisite

All `brew` commands. Apple Silicon uses `/opt/homebrew`; Intel uses `/usr/local`. After each install there's a verification command — run them.

### 0.1 Homebrew

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
brew --version
# Apple Silicon only: add brew to PATH if the installer asks you to
echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
eval "$(/opt/homebrew/bin/brew shellenv)"
```

### 0.2 Git

```bash
brew install git
git --version
```

### 0.3 Docker Desktop (engine + Compose v2)

```bash
brew install --cask docker
open -a Docker          # launches Docker Desktop
# In Settings → Resources: give it at least 4 CPU / 8 GB RAM (more is better).
# In Settings → Kubernetes: enable Kubernetes if you want the local K8s option.
```

Verify:

```bash
docker --version            # ≥ 24
docker compose version      # ≥ v2.20
docker run --rm hello-world
```

### 0.4 Python 3.12 + virtualenv

```bash
brew install python@3.12
python3.12 --version
python3.12 -m venv .venv && source .venv/bin/activate && python -V
```

### 0.5 Node.js 20 LTS + npm

Install via `nvm` so you can switch Node versions cleanly:

```bash
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
export NVM_DIR="$HOME/.nvm" && . "$NVM_DIR/nvm.sh"
nvm install 20 && nvm use 20
node -v && npm -v           # v20.x, ≥ 10.x
```

### 0.6 AWS CLI v2

```bash
brew install awscli
aws --version                        # aws-cli/2.x
aws configure                        # access key / secret / region us-east-1 / output json
aws sts get-caller-identity          # sanity check
```

### 0.7 Terraform 1.6+

```bash
brew tap hashicorp/tap
brew install hashicorp/tap/terraform
terraform -version                   # ≥ 1.6.0
```

### 0.8 kubectl

```bash
brew install kubectl
kubectl version --client
```

### 0.9 Helm 3

```bash
brew install helm
helm version
```

### 0.10 eksctl

```bash
brew tap weaveworks/tap
brew install weaveworks/tap/eksctl
eksctl version
```

### 0.11 k9s, kubectx, stern (quality-of-life CLIs)

```bash
brew install k9s kubectx stern jq yq
```

- `k9s` — TUI for the cluster.
- `kubectx` / `kubens` — fast context + namespace switching.
- `stern` — tail logs across all pods of a deployment.
- `jq` / `yq` — JSON/YAML munging (used in the smoke-test).

### 0.12 Local Kubernetes — pick ONE

**A. Docker Desktop Kubernetes** (easiest — just flip the toggle in Settings → Kubernetes and wait).

**B. kind (Kubernetes-in-Docker):**

```bash
brew install kind
```

**C. minikube:**

```bash
brew install minikube
```

### 0.13 GitHub CLI

```bash
brew install gh
gh auth login
```

### 0.14 Data & messaging infra — native install (optional)

Docker Compose already runs Mongo, Redis, and RabbitMQ for local dev. Install natively only if you want to run them on the host.

#### MongoDB 7

```bash
brew tap mongodb/brew
brew install mongodb-community@7.0
brew services start mongodb-community@7.0

# Verify
mongosh --eval 'db.runCommand({ ping: 1 })'     # { ok: 1 }
# URI: mongodb://localhost:27017
```

Seed the app DB + indexes (services also do this on boot):

```bash
mongosh <<'JS'
use tracksplitai
db.users.createIndex({ email: 1 }, { unique: true })
db.expenses.createIndex({ user_id: 1, created_at: -1 })
db.expenses.createIndex({ category: 1 })
JS
```

#### Redis 7

```bash
brew install redis
brew services start redis

# Verify
redis-cli ping                                  # PONG
# URL: redis://localhost:6379/0
```

#### RabbitMQ 3.13 (with management UI)

```bash
brew install rabbitmq
brew services start rabbitmq

# Management plugin (usually on by default in the brew cask — force-enable to be safe)
/opt/homebrew/sbin/rabbitmq-plugins enable rabbitmq_management

# Verify
rabbitmqctl status
# UI:   http://localhost:15672   (guest / guest)
# AMQP: amqp://guest:guest@localhost:5672/
```

Optional — create a dedicated app user:

```bash
rabbitmqctl add_user tracksplit 'choose-a-strong-one'
rabbitmqctl set_user_tags tracksplit administrator
rabbitmqctl set_permissions -p / tracksplit '.*' '.*' '.*'
# Then set RABBITMQ_URL=amqp://tracksplit:...@localhost:5672/ in .env
```

### 0.15 External accounts + API keys

| Service | URL | Env var it populates |
|---|---|---|
| Gemini (Google AI Studio) | https://aistudio.google.com/app/apikey | `GEMINI_API_KEY` |
| Stripe (test mode ok locally) | https://dashboard.stripe.com/test/apikeys | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ID` |
| AWS account + IAM user with EKS/ECR/VPC/IAM perms | https://console.aws.amazon.com/ | CLI credentials |
| Brevo (or any SMTP provider, optional) | https://app.brevo.com | `SMTP_*` |
| GitHub repo with Actions enabled | — | `AWS_ACCOUNT_ID` secret |

---

## Step 1 — Clone & configure

```bash
git clone <your-fork-url> TrackSplitAI
cd TrackSplitAI
cp .env.example .env
```

Edit `.env`:

- `JWT_SECRET` — long random string. Generate: `openssl rand -hex 48`.
- `GEMINI_API_KEY` — from AI Studio.
- `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ID` — optional locally, required for the Stripe flows.
- Leave `MONGO_URI`, `REDIS_URL`, `RABBITMQ_URL` at the Compose defaults (`mongo`, `redis`, `rabbitmq` are Docker Compose service names).

---

## Step 2 — Run the full stack locally

```bash
docker compose up --build
# -d to detach; add `--remove-orphans` if you've been iterating
```

Brings up:

- `mongo` (27017), `redis` (6379), `rabbitmq` (5672 + UI on 15672)
- 7 microservices (8001–8007)
- `api-gateway` (8000)
- `frontend` (3000)

Verify everything is live:

```bash
for p in 8000 8001 8002 8003 8004 8005 8006 8007; do
  printf "port %s: " "$p"
  curl -s "http://localhost:$p/health" || echo "(failed)"
  echo
done
```

Open **http://localhost:3000** for the app; **http://localhost:15672** (guest/guest) for RabbitMQ.

---

## Step 3 — End-to-end smoke test

```bash
# 1. Signup
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/signup \
  -H 'Content-Type: application/json' \
  -d '{"email":"demo@tracksplitai.com","password":"supersecret123"}' \
  | jq -r .access_token)
echo "$TOKEN"

# 2. Create an expense
curl -s -X POST http://localhost:8000/api/expenses \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"amount":42.50,"merchant":"Starbucks","description":"Latte and muffin"}' | jq

# 3. Tail the AI consumer as it categorizes it
docker compose logs -f ai-categorization-service

# 4. Read back the now-categorized expense
curl -s http://localhost:8000/api/expenses -H "Authorization: Bearer $TOKEN" | jq

# 5. Analytics + insights
curl -s http://localhost:8000/api/analytics/summary -H "Authorization: Bearer $TOKEN" | jq
curl -s http://localhost:8000/api/ai/insights       -H "Authorization: Bearer $TOKEN" | jq
```

---

## Step 4 — Run Kubernetes locally

Pick the matching sub-section for the option you chose in Step 0.12.

### 4.A — Docker Desktop Kubernetes

Already running after you enabled the toggle. Switch context and go:

```bash
kubectl config use-context docker-desktop
kubectl get nodes            # should show "docker-desktop" Ready
```

### 4.B — kind

Create a 3-node cluster (1 control-plane + 2 workers) with port mappings so NGINX ingress reaches `localhost`:

```bash
cat > /tmp/kind-tracksplit.yaml <<'EOF'
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
  - role: control-plane
    kubeadmConfigPatches:
      - |
        kind: InitConfiguration
        nodeRegistration:
          kubeletExtraArgs:
            node-labels: "ingress-ready=true"
    extraPortMappings:
      - { containerPort: 80,  hostPort: 80,  protocol: TCP }
      - { containerPort: 443, hostPort: 443, protocol: TCP }
  - role: worker
  - role: worker
EOF

kind create cluster --name tracksplitai --config /tmp/kind-tracksplit.yaml
kubectl cluster-info --context kind-tracksplitai
kubectl get nodes
```

Load a locally-built image into kind (skips the registry for dev):

```bash
docker build -t tracksplitai/api-gateway:dev -f api-gateway/Dockerfile .
kind load docker-image tracksplitai/api-gateway:dev --name tracksplitai
```

### 4.C — minikube

```bash
minikube start --kubernetes-version=v1.30.0 --cpus=4 --memory=8g --driver=docker
minikube addons enable metrics-server
minikube addons enable ingress            # skip the separate nginx install in Step 5
kubectl config use-context minikube
kubectl get nodes
```

### 4.D — Create the namespace and base config

Works on any of the above:

```bash
kubectl apply -f k8s/configmaps/
kubectl get ns tracksplitai
```

---

## Step 5 — Install cluster-wide tooling

Infra add-ons that live outside the `tracksplitai` namespace.

### 5.1 metrics-server (required for HPAs)

Docker Desktop + kind don't ship with one; minikube does (see Step 4.C).

```bash
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml

# Local clusters need to trust self-signed kubelet certs:
kubectl -n kube-system patch deployment metrics-server --type='json' \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'

kubectl -n kube-system rollout status deploy/metrics-server
kubectl top nodes                 # should return CPU/memory within ~30s
```

### 5.2 NGINX Ingress Controller

Skip on minikube if you enabled the `ingress` addon.

```bash
helm repo add ingress-nginx https://kubernetes.github.io/ingress-nginx
helm repo update

# On EKS:
helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx \
  -n ingress-nginx --create-namespace \
  --set controller.service.type=LoadBalancer

# On kind (use hostPort instead of LB):
helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx \
  -n ingress-nginx --create-namespace \
  --set controller.service.type=NodePort \
  --set controller.hostPort.enabled=true

kubectl -n ingress-nginx rollout status deploy/ingress-nginx-controller
```

### 5.3 cert-manager

```bash
helm repo add jetstack https://charts.jetstack.io
helm repo update
helm upgrade --install cert-manager jetstack/cert-manager \
  -n cert-manager --create-namespace \
  --set crds.enabled=true

kubectl -n cert-manager rollout status deploy/cert-manager
```

Create a Let's Encrypt issuer (prod):

```bash
kubectl apply -f - <<'EOF'
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt-prod
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: you@tracksplitai.com
    privateKeySecretRef: { name: letsencrypt-prod }
    solvers:
      - http01:
          ingress: { class: nginx }
EOF
```

### 5.4 External Secrets Operator (sync from AWS Secrets Manager)

Recommended over committing K8s Secret manifests.

```bash
helm repo add external-secrets https://charts.external-secrets.io
helm repo update
helm upgrade --install external-secrets external-secrets/external-secrets \
  -n external-secrets --create-namespace --set installCRDs=true

kubectl -n external-secrets rollout status deploy/external-secrets
```

### 5.5 Cluster Autoscaler (EKS only)

Terraform already tags the node group for auto-discovery. Install the controller:

```bash
helm repo add autoscaler https://kubernetes.github.io/autoscaler
helm upgrade --install cluster-autoscaler autoscaler/cluster-autoscaler \
  -n kube-system \
  --set autoDiscovery.clusterName=tracksplitai-eks \
  --set awsRegion=us-east-1
```

---

## Step 6 — Install data & messaging infra in-cluster

StatefulSets via Bitnami charts. Good for dev/staging. For production see [Section 6.4](#64-production-alternative-managed-services-on-aws).

```bash
helm repo add bitnami https://charts.bitnami.com/bitnami
helm repo update
```

### 6.1 MongoDB

```bash
helm upgrade --install mongo bitnami/mongodb \
  -n tracksplitai --create-namespace \
  --set architecture=replicaset \
  --set replicaCount=3 \
  --set auth.enabled=true \
  --set auth.rootUser=admin \
  --set auth.rootPassword='choose-a-strong-one' \
  --set auth.usernames={tracksplit} \
  --set auth.passwords={'app-password-here'} \
  --set auth.databases={tracksplitai} \
  --set persistence.size=20Gi \
  --set metrics.enabled=true

kubectl -n tracksplitai rollout status statefulset/mongo-mongodb
kubectl -n tracksplitai get pods -l app.kubernetes.io/name=mongodb

# In-cluster URI → put this into your K8s Secret:
#   mongodb://tracksplit:app-password-here@mongo-mongodb-headless:27017/tracksplitai?replicaSet=rs0
```

Useful:

```bash
# Shell into primary
kubectl -n tracksplitai exec -it mongo-mongodb-0 -- \
  mongosh -u tracksplit -p 'app-password-here' --authenticationDatabase tracksplitai
# Manual backup
kubectl -n tracksplitai exec mongo-mongodb-0 -- \
  mongodump --uri="mongodb://tracksplit:app-password-here@localhost:27017/tracksplitai"
```

### 6.2 Redis

```bash
helm upgrade --install redis bitnami/redis \
  -n tracksplitai \
  --set architecture=replication \
  --set replica.replicaCount=2 \
  --set auth.enabled=true \
  --set auth.password='redis-app-password' \
  --set master.persistence.size=8Gi \
  --set metrics.enabled=true

# Primary svc:  redis-master.tracksplitai:6379
# Read replicas: redis-replicas.tracksplitai:6379
# Update REDIS_URL in your Secret:
#   redis://:redis-app-password@redis-master:6379/0

kubectl -n tracksplitai exec -it redis-master-0 -- \
  redis-cli -a 'redis-app-password' PING                 # PONG
```

Sentinel (HA failover) alternative:

```bash
helm upgrade --install redis bitnami/redis \
  -n tracksplitai \
  --set sentinel.enabled=true \
  --set auth.password='redis-app-password'
```

### 6.3 RabbitMQ (clustered, 3 nodes)

```bash
helm upgrade --install rabbitmq bitnami/rabbitmq \
  -n tracksplitai \
  --set replicaCount=3 \
  --set auth.username=tracksplit \
  --set auth.password='rabbit-app-password' \
  --set auth.erlangCookie='long-random-cookie-value' \
  --set persistence.size=8Gi \
  --set metrics.enabled=true \
  --set extraPlugins="rabbitmq_management rabbitmq_peer_discovery_k8s rabbitmq_prometheus"

# AMQP: rabbitmq.tracksplitai:5672
# Mgmt UI: kubectl -n tracksplitai port-forward svc/rabbitmq 15672:15672
#   → http://localhost:15672  (tracksplit / rabbit-app-password)
# Update RABBITMQ_URL in your Secret:
#   amqp://tracksplit:rabbit-app-password@rabbitmq:5672/
```

Pre-declare the exchange + DLX (optional — services do this idempotently on boot):

```bash
kubectl -n tracksplitai exec -it rabbitmq-0 -- rabbitmqadmin \
  -u tracksplit -p 'rabbit-app-password' \
  declare exchange name=tracksplitai     type=topic durable=true
kubectl -n tracksplitai exec -it rabbitmq-0 -- rabbitmqadmin \
  -u tracksplit -p 'rabbit-app-password' \
  declare exchange name=tracksplitai.dlx type=topic durable=true
```

### 6.4 Production alternative: managed services on AWS

| In-cluster chart | Managed AWS equivalent            | Why switch                                     |
|------------------|-----------------------------------|------------------------------------------------|
| Bitnami MongoDB  | **MongoDB Atlas** or **DocumentDB** | Backups, PITR, zero ops                       |
| Bitnami Redis    | **Amazon ElastiCache for Redis**  | Multi-AZ, auto failover, patching              |
| Bitnami RabbitMQ | **Amazon MQ for RabbitMQ**        | Clustering + broker upgrades done for you      |

Swap the chart endpoints with the managed ones and update `MONGO_URI` / `REDIS_URL` / `RABBITMQ_URL` in the Secret. Nothing else in the app changes.

---

## Step 7 — Install observability

### 7.1 Prometheus + Grafana (kube-prometheus-stack)

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace \
  -f observability/prometheus/values.yaml

kubectl -n monitoring get pods
# Grafana
kubectl -n monitoring port-forward svc/kps-grafana 3001:80
# open http://localhost:3001  (admin / admin — change it)
```

Import the dashboard: Grafana → Dashboards → Import → paste `observability/grafana/dashboard-tracksplitai.json`.

### 7.2 Loki + promtail (logs)

```bash
helm repo add grafana https://grafana.github.io/helm-charts
helm upgrade --install loki grafana/loki-stack \
  -n monitoring \
  --set promtail.enabled=true \
  --set grafana.enabled=false

# Wire it in: Grafana → Connections → Data sources → Add Loki → URL: http://loki:3100
```

### 7.3 OpenTelemetry Collector (traces)

```bash
helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts
helm upgrade --install otel open-telemetry/opentelemetry-collector \
  -n monitoring \
  --set mode=deployment \
  --set config.exporters.otlp.endpoint="tempo:4317"   # or a Jaeger endpoint
```

`OTEL_EXPORTER_OTLP_ENDPOINT` in every service points at this collector (set in `k8s/configmaps/app-config.yaml`).

---

## Step 8 — Provision AWS infrastructure (Terraform)

```bash
cd terraform
terraform init
terraform plan -out tf.plan
terraform apply tf.plan
# Creates: VPC (3 AZs), EKS 1.30, managed node group (t3.large x3, autoscale to 20),
#          9 ECR repos, NGINX ingress (helm), IAM roles.
```

Outputs:

```bash
terraform output cluster_name           # tracksplitai-eks
terraform output cluster_endpoint
terraform output ecr_registry           # 000000000000.dkr.ecr.us-east-1.amazonaws.com
```

---

## Step 9 — Configure kubectl + push images to ECR

```bash
aws eks update-kubeconfig --name tracksplitai-eks --region us-east-1
kubectl get nodes

ECR=$(terraform -chdir=terraform output -raw ecr_registry)
aws ecr get-login-password --region us-east-1 \
  | docker login --username AWS --password-stdin "$ECR"

# Build + push all images (same as CI matrix)
TAG=v$(date +%Y%m%d%H%M%S)
for svc in api-gateway auth-service user-service expense-service \
           ai-categorization-service payment-service notification-service analytics-service; do
  if [ "$svc" = "api-gateway" ]; then DF="api-gateway/Dockerfile"; else DF="services/$svc/Dockerfile"; fi
  docker build -f "$DF" -t "tracksplitai/$svc:$TAG" .
  docker tag  "tracksplitai/$svc:$TAG" "$ECR/tracksplitai/$svc:$TAG"
  docker push "$ECR/tracksplitai/$svc:$TAG"
done

# Frontend
docker build -f frontend/Dockerfile -t "tracksplitai/frontend:$TAG" ./frontend
docker tag  "tracksplitai/frontend:$TAG" "$ECR/tracksplitai/frontend:$TAG"
docker push "$ECR/tracksplitai/frontend:$TAG"
```

Remember `$TAG` — it's used by `envsubst` in the next step.

> **Apple Silicon note:** EKS nodes are x86_64 by default. `docker build` on M-series produces arm64 by default. Force the correct arch: `docker buildx build --platform=linux/amd64 -f ...`.

---

## Step 10 — Deploy TrackSplitAI to EKS

```bash
# 1. Namespace + config
kubectl apply -f k8s/configmaps/

# 2. Secrets — use ESO if you installed it in Step 5.4, otherwise one-off:
cp k8s/secrets/app-secrets.example.yaml /tmp/app-secrets.yaml
# edit /tmp/app-secrets.yaml with real values (DO NOT commit)
kubectl apply -f /tmp/app-secrets.yaml

# 3. Render deployments with the image tag
export ECR_REGISTRY="$ECR"
export IMAGE_TAG="$TAG"
for f in k8s/deployments/*.yaml; do envsubst < "$f" | kubectl apply -f -; done

# 4. Services, autoscalers, ingress
kubectl apply -f k8s/services/
kubectl apply -f k8s/autoscaling/
kubectl apply -f k8s/ingress/

# 5. Watch rollouts
kubectl -n tracksplitai get pods -w
```

---

## Step 11 — DNS + TLS (cert-manager)

1. Find the ingress LB hostname:

   ```bash
   kubectl -n ingress-nginx get svc ingress-nginx-controller \
     -o jsonpath='{.status.loadBalancer.ingress[0].hostname}'
   ```

2. In Route53 (or your DNS provider) create CNAME/ALIAS records:
   - `api.tracksplitai.com` → LB hostname
   - `app.tracksplitai.com` → LB hostname

3. Within ~1–2 min cert-manager will provision Let's Encrypt certs for the hosts in `k8s/ingress/gateway-ingress.yaml`. Verify:

   ```bash
   kubectl -n tracksplitai get certificate
   kubectl -n tracksplitai describe certificate tracksplitai-tls
   ```

---

## Step 12 — Wire up CI/CD (GitHub Actions + OIDC)

1. **Create the OIDC provider in AWS** (once per account):

   ```bash
   aws iam create-open-id-connect-provider \
     --url https://token.actions.githubusercontent.com \
     --client-id-list sts.amazonaws.com \
     --thumbprint-list 6938fd4d98bab03faadb97b34396831e3780aea1
   ```

2. **Create the deployer role (`github-oidc-deployer`)** with a trust policy:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Principal": { "Federated": "arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com" },
       "Action": "sts:AssumeRoleWithWebIdentity",
       "Condition": {
         "StringEquals": {
           "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
           "token.actions.githubusercontent.com:sub": "repo:<GH_OWNER>/<GH_REPO>:ref:refs/heads/main"
         }
       }
     }]
   }
   ```

   Attach: `AmazonEC2ContainerRegistryPowerUser`, `AmazonEKSClusterPolicy`, plus a scoped inline policy for `eks:DescribeCluster` and `eks:AccessKubernetesApi`.

3. **EKS access entry for the role:**

   ```bash
   aws eks create-access-entry --cluster-name tracksplitai-eks \
     --principal-arn arn:aws:iam::<ACCOUNT_ID>:role/github-oidc-deployer \
     --type STANDARD
   aws eks associate-access-policy --cluster-name tracksplitai-eks \
     --principal-arn arn:aws:iam::<ACCOUNT_ID>:role/github-oidc-deployer \
     --access-scope type=cluster \
     --policy-arn arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy
   ```

4. **Add the `AWS_ACCOUNT_ID` GitHub repo secret:**

   ```bash
   gh secret set AWS_ACCOUNT_ID --body "<ACCOUNT_ID>"
   ```

5. **Push to `main`.** `.github/workflows/ci-cd.yml` lints, Trivy-scans, matrix-builds 9 images, pushes to ECR, deploys via `kubectl`, and auto-rolls-back on failure.

---

## Step 13 — Load testing

```bash
pip install locust
locust -f tests/locustfile.py --host http://localhost:8000   # local
# or point at the cluster:
locust -f tests/locustfile.py --host https://api.tracksplitai.com
# open http://localhost:8089 and ramp users
```

Target: p95 < 200ms for `GET /api/expenses` (warm cache), 100K+ RPS sustained across HPA-scaled pods.

---

## Step 14 — Add a new microservice

Example: `billing-service`.

```bash
mkdir -p services/billing-service/app
cp services/user-service/requirements.txt  services/billing-service/
cp services/user-service/Dockerfile        services/billing-service/Dockerfile
# macOS sed requires '' after -i
sed -i '' 's|services/user-service|services/billing-service|g; s|8002|8008|g' \
  services/billing-service/Dockerfile
```

1. Create `services/billing-service/app/main.py` (start from `user-service/app/main.py`).
2. Add any new events to `shared/events/schemas.py`.
3. Add the service to `docker-compose.yml` with a unique port.
4. Copy an existing deployment/service/HPA YAML under `k8s/`, rename, adjust port.
5. Register the route prefix in `api-gateway/app/main.py` (`ROUTE_MAP`).
6. Add it to the `build-push` and `deploy` matrices in `.github/workflows/ci-cd.yml`.

---

## Step 15 — Common operations cheatsheet

| Task                                     | Command                                                                        |
|------------------------------------------|--------------------------------------------------------------------------------|
| Tail a deployment's logs                 | `kubectl -n tracksplitai logs -f deploy/expense-service`                       |
| Tail across all pods of a deployment     | `stern -n tracksplitai -l app=expense-service`                                 |
| Restart a deployment                     | `kubectl -n tracksplitai rollout restart deploy/expense-service`               |
| Manually scale                           | `kubectl -n tracksplitai scale deploy/expense-service --replicas=10`           |
| HPA status                               | `kubectl -n tracksplitai get hpa`                                              |
| Port-forward Mongo for debugging         | `kubectl -n tracksplitai port-forward svc/mongo-mongodb-headless 27017:27017`  |
| Shell into a pod                         | `kubectl -n tracksplitai exec -it deploy/auth-service -- sh`                   |
| Drain a failing node                     | `kubectl drain <node> --ignore-daemonsets --delete-emptydir-data`              |
| Rotate JWT secret                        | edit Secret → `kubectl -n tracksplitai rollout restart deployment --all`        |
| Replay DLQ                               | RabbitMQ UI → Shovel from `tracksplitai.dlx` back to the main exchange         |
| Watch rollouts                           | `kubectl -n tracksplitai get pods -w`                                          |
| TUI cluster view                         | `k9s -n tracksplitai`                                                          |

Stop local brew services when you're done:

```bash
brew services stop mongodb-community@7.0
brew services stop redis
brew services stop rabbitmq
```

---

## Step 16 — Teardown

```bash
# App only
kubectl delete namespace tracksplitai

# Local kind cluster
kind delete cluster --name tracksplitai

# Full AWS stack (careful — destroys ECR too)
cd terraform && terraform destroy
```

---

## Troubleshooting

| Symptom                                                 | Likely cause & fix                                                                                   |
|---------------------------------------------------------|------------------------------------------------------------------------------------------------------|
| `docker compose up` fails on port bind                  | Something already on 3000/8000/27017 — `lsof -i :PORT` and kill, or change the host port in compose. |
| Services can't reach `mongo`/`rabbitmq`                 | Wait 20s on first boot (health checks); then `docker compose logs mongo rabbitmq`.                   |
| `401 missing bearer token` on `/api/expenses`           | Token expired (30 min). Re-login, or call `/api/auth/refresh`.                                        |
| AI never categorizes expenses                           | Missing/invalid `GEMINI_API_KEY`, or model name wrong. Tail `ai-categorization-service` logs.         |
| Stripe webhook 400 "invalid signature"                  | `STRIPE_WEBHOOK_SECRET` mismatch; use `stripe listen --forward-to http://localhost:8000/api/payments/webhook` locally to get a fresh one. |
| `kubectl top nodes` → "Metrics API not available"       | metrics-server missing or not ready. Re-do Step 5.1 (kind/docker-desktop need the `--kubelet-insecure-tls` patch). |
| `HPA unknown / <unknown>`                               | Same cause as above — HPAs depend on metrics-server.                                                  |
| Pods stuck `ImagePullBackOff`                           | `envsubst` wasn't run, or ECR login expired. Re-auth ECR and re-`envsubst` the deployment.           |
| `exec format error` in pods on EKS                      | Apple Silicon built an arm64 image and pushed to an amd64 node. Rebuild with `docker buildx build --platform=linux/amd64`. |
| `403` from ECR when pushing                             | Wrong AWS account / region in `docker login`; re-run `aws ecr get-login-password`.                    |
| `Certificate` stuck in `Issuing`                        | DNS not resolving yet, or ingress path blocked. `kubectl describe certificate` — watch for HTTP-01 challenge errors. |
| GitHub Actions → `AccessDenied: sts:AssumeRoleWithWebIdentity` | Trust policy `sub` doesn't match the repo/branch. Fix the condition in Step 12.2.               |
| Cluster Autoscaler doesn't scale up                     | Pod missing `requests.cpu/memory`. All our manifests already set these — check your new services.    |
| Homebrew "can't be opened because the developer cannot be verified" | macOS Gatekeeper — `xattr -d com.apple.quarantine /opt/homebrew/bin/<tool>`.              |
| `brew install rabbitmq` → `brew link erlang` fails, "Target /opt/homebrew/bin/typer already exists" | A Python `typer` CLI is squatting that path. Fix: `rm /opt/homebrew/bin/typer && brew link erlang && brew services restart rabbitmq`. Alternative: `brew link --overwrite erlang`. Reinstall typer later with `pip install typer` if you need it. |
| `rabbitmq-plugins enable rabbitmq_management` → `env: escript: No such file or directory` | Same cause — erlang isn't symlinked. Run the fix above, then re-run the plugins command. |
