# TrackSplitAI Runbook

On-call procedures for common incidents. Paged at 2am? Start here.

---

## Quick triage

```bash
# Cluster state
kubectl -n tracksplitai get pods -o wide
kubectl -n tracksplitai get events --sort-by=.lastTimestamp | tail -30
kubectl -n tracksplitai top pods

# Per-service health (gateway aggregates)
curl -s https://api.tracksplitai.com/health | jq

# RabbitMQ queue depths
kubectl -n tracksplitai exec deploy/rabbitmq -- rabbitmqctl list_queues name messages_ready messages_unacknowledged
```

---

## Alert: HTTP 5xx rate elevated

1. Check which service is failing:
   ```bash
   kubectl -n tracksplitai logs -l app.kubernetes.io/part-of=tracksplitai --tail=200 --since=10m | grep -E '50[0-9]'
   ```
2. Check `health` of each (gateway exposes deep deps):
   ```bash
   curl -s https://api.tracksplitai.com/health
   ```
3. If `redis` or `mongo` reports `down`, see the Mongo / Redis sections below.
4. If a single service is the source: `kubectl rollout undo deploy/<svc>` to
   revert; then triage the bad deploy from CI artifacts.

## Alert: rate limiter false-blocking

Symptom: many 429s, real users complaining.

The gateway falls open if Redis is unreachable, so 429 storms come from a
real spike or a stuck bucket key. Check:

```bash
kubectl -n tracksplitai exec deploy/redis -- redis-cli --scan --pattern 'ratelimit:*' | head
```

If a single user is the source (compromised credential / bot), revoke their
refresh tokens:

```bash
# Connect to redis and SCAN/DELETE refresh:<user_id>:*
kubectl -n tracksplitai exec deploy/redis -- redis-cli --scan --pattern 'refresh:<user_id>:*' \
  | xargs -r kubectl -n tracksplitai exec deploy/redis -- redis-cli del
```

## Alert: dead-letter queue depth > 0

DLQ is the catch-all bound to `tracksplitai.dlx`. Anything sitting there has
exhausted retries.

```bash
kubectl -n tracksplitai exec deploy/rabbitmq -- rabbitmqctl list_queues name messages_ready
# Drain into a file for inspection:
kubectl -n tracksplitai exec deploy/rabbitmq -- rabbitmqadmin get queue=tracksplitai.dlq count=20
```

Decide per message:
- **Bug** in the consumer → fix + redeploy → publish replay back to original
  routing key.
- **Bad payload** → ack + drop, log to `notification_failures` / audit table.

## Alert: AI categorization circuit breaker open

Symptom: `gemini_circuit=open` on the ai-categorization-service `/health`.

The breaker auto-resets every 30s (half-open probe). If it stays open:

1. Check Gemini status: https://status.cloud.google.com
2. Verify `GEMINI_API_KEY` rotated correctly:
   ```bash
   kubectl -n tracksplitai exec deploy/ai-categorization-service -- env | grep GEMINI
   ```
3. The fallback "Other" category is acceptable — we don't block expense
   creation on Gemini outages. Don't escalate unless duration > 1 hour.

## Incident: MongoDB primary down

If you're using MongoDB Atlas / DocumentDB (production), AWS handles failover
— monitor and verify the secondary is now primary.

For the docker-compose / single-node fallback:

```bash
# Restart Mongo
kubectl -n tracksplitai rollout restart statefulset/mongo
# Restore from latest backup if data is lost
aws backup start-restore-job --recovery-point-arn <arn> --resource-type EBS ...
```

## Incident: Stripe webhook flood

Stripe retries on any 5xx. Idempotency is enforced via
`stripe_webhook_events` collection (event.id is the `_id`), so safe.

If they're piling up because the queue is slow: scale the payment-service
HPA temporarily and check RabbitMQ publish latency.

## Incident: leaked refresh token

```bash
# Revoke ALL refresh tokens for a user (forces re-auth on every device)
kubectl -n tracksplitai exec deploy/redis -- redis-cli --scan --pattern 'refresh:<user_id>:*' \
  | xargs -r kubectl -n tracksplitai exec deploy/redis -- redis-cli del
```

The next refresh attempt with the leaked jti will fail and trigger
reuse-detection, which nukes the family — so subsequent refreshes from the
attacker also fail.

## Incident: bad deploy

```bash
kubectl -n tracksplitai rollout undo deploy/<svc>
kubectl -n tracksplitai rollout status deploy/<svc>
```

The CI/CD pipeline does this automatically on probe failure within a 5-min
window, but manual rollback is faster if you spot a regression in metrics.

---

## Backups & DR

- **Daily AWS Backup** for any tagged EBS volumes (Terraform sets this up
  automatically, retention 35d).
- **Mongo dumps** to S3 are out of scope for the open-source manifests —
  use Atlas continuous backups + point-in-time restore in production.
- **Terraform state** is in S3 (`tracksplitai-tfstate`) with DynamoDB
  locking. Don't `terraform force-unlock` without slack-confirming first.

## Distributed tracing

OpenTelemetry collector endpoint is set via `OTEL_EXPORTER_OTLP_ENDPOINT`.
Each request gets an `x-request-id` from the gateway; this propagates
through HTTP headers and RabbitMQ message headers (see
[shared/utils/rabbitmq.py](shared/utils/rabbitmq.py)) so a single user
action can be followed end-to-end.

To find one trace:

```bash
kubectl -n tracksplitai logs -l app.kubernetes.io/part-of=tracksplitai --since=1h \
  | grep '<request-id>'
```

## Known follow-ups (not yet automated)

- **Service mesh / mTLS**: traffic between pods is plaintext; install Linkerd
  or Istio for mutual TLS. Tracked in SECURITY.md.
- **End-to-end tests** (Playwright signup→payment→insights). Skeleton lives
  in `tests/e2e/` (placeholder).
- **Egress IP allowlist**: per-vendor IP allowlists rotate weekly; today we
  whitelist 443/TCP to the public internet. Long term: egress proxy with
  SNI-based allowlist (Envoy).
