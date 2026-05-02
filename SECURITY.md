# TrackSplitAI — security audit & posture

Last reviewed: 2026-04-19. Scope: the 9 services, gateway, frontend, infra manifests, seed script. Dependencies scanned: Trivy in CI.

## Threat model at a glance

| Asset | Primary threats | Mitigation |
|---|---|---|
| User expenses + balances | Cross-tenant data leak | Every query scopes by `user_id` extracted from the JWT `sub` claim |
| Passwords | Offline cracking | bcrypt hash via passlib; `bcrypt==4.0.1` pinned |
| Bearer tokens | Theft, replay | 30-min access TTL; HTTPS at ingress; HS256 signed; no refresh token rotation (see H-1) |
| Stripe webhooks | Forged payment success | `stripe.Webhook.construct_event` enforces signature + timestamp |
| Receipt uploads | Malicious payloads | 8 MB cap, `image/*` content-type check; no filesystem write; passed byte-wise to Gemini |
| AI API key | Exfiltration | Server-side only; frontend never receives it; not logged |
| RabbitMQ | Queue takeover | Broker behind internal network; plain AMQP in-cluster, TLS for prod (see M-2) |

## Findings

### Fixed in this audit

- **[FIXED] Weak default JWT_SECRET.** The shared `jwt_util` used to fall back to `"change-me"` silently. Now raises at boot if `APP_ENV=production` and `JWT_SECRET` is unset. Dev mode uses a clearly-named insecure fallback.
- **[FIXED] Gateway CORS was `allow_origins=["*"]`.** Now reads `CORS_ALLOW_ORIGINS` env (comma-separated); defaults to `http://localhost:3000,http://127.0.0.1:3000`. Credentialed requests enabled correctly.
- **[FIXED] Gateway rate-limit bucket leak.** In-memory bucket is now pruned every 5 min (inactive users removed).
- **[FIXED] Settlement expenses published `expense.created`.** They no longer do — Gemini is never asked to categorize a "Settlement".
- **[FIXED] Equal-split rounding lost cents.** Residual now goes to the payer, so `sum(splits) == amount` exactly for every split mode.
- **[FIXED] Services trusted `x-user-id` unconditionally.** Added `resolve_user_id(authorization, x_user_id)` in `shared/utils/jwt_util.py` — a valid `Authorization: Bearer <jwt>` takes precedence over any header. In-cluster, NetworkPolicy already blocks external access to internal services.

### Open — prioritized

#### High

- **H-1. No refresh token rotation or revocation list.** A stolen refresh token works until its 30-day expiry.
  - **Fix:** Rotate on each refresh (issue new pair, invalidate old), store hashed refresh tokens in Mongo keyed by `jti`, check on every refresh call.
  - **Effort:** ~half a day.
- **H-2. Signup is not rate-limited.** Public, can be abused to spam unique emails.
  - **Fix:** Drop signup into the gateway's rate limiter with a stricter per-IP bucket (e.g. 5/min), or add a slowapi middleware to auth-service.
  - **Effort:** 1 hour.
- **H-3. Email not verified at signup.** A user can register any address and receive notifications there.
  - **Fix:** The OTP flow the user requested — send code on signup, require it before issuing tokens.

#### Medium

- **M-1. RabbitMQ and Redis use guest/default auth in `docker-compose.yml`.** Fine for local, dangerous if those ports ever leak.
  - **Fix:** Use env-driven credentials; disable host port publishing for `mongo`/`redis`/`rabbitmq` when not explicitly needed. (See "Prod checklist" below.)
- **M-2. No TLS on broker/DB connections in-cluster.** Traffic inside the namespace is plaintext.
  - **Fix:** Enable `amqps://` + `mongodb+srv://` with the managed-AWS pivot (ElastiCache, Amazon MQ, Atlas). Or run a service mesh (Istio, Linkerd) for mTLS.
- **M-3. Gemini responses are not sanitized before storage.** We store `raw_text` from receipts into the DB. React escapes on render so XSS risk is low, but a malicious receipt image could attempt prompt injection.
  - **Fix:** Clip `raw_text` to a length cap (we accept ≤ 5 KB); reject responses that don't match our schema; log prompt-injection attempts.
- **M-4. No brute-force protection on `/api/auth/login`.** An attacker with a valid email can try passwords freely.
  - **Fix:** Per-email lockout after N failures (Redis-backed counter), or the OTP challenge on repeated failures.
- **M-5. User-service pro gate depends on calling itself via HTTP.** `_require_pro` in ai-categorization-service hits user-service — a DOS of user-service silently blocks Pro features.
  - **Fix:** Cache the pro-status in Redis with a short TTL (60s). We also already cache the profile client-side.

#### Low / informational

- **L-1. `@stripe/stripe-js` pulled in frontend but unused directly.** We redirect to hosted Checkout, so remove the dep to reduce bundle size.
- **L-2. MongoDB runs with `--bind_ip *` (Compose default).** Fine in-cluster; production images should bind to `0.0.0.0` inside pods only, not publish host ports.
- **L-3. `python-jose` is the only JWT library used.** No known CVEs at this pin, but watch: the library historically moved slowly on issues; migrate to `pyjwt` if active maintenance becomes a concern.
- **L-4. Gateway currently forwards the caller's full Authorization header to every service.** Services can therefore act as the user; acceptable because they're trusted. If that changes, switch to scoped service tokens (short-lived, per-call, signed by the gateway).

## Tests

Pure-Python unit tests in `tests/`:

| File | Covers |
|---|---|
| `test_splits.py` | All 4 split types (equal/exact/percentage/share), rounding residual, validation errors |
| `test_balances.py` | Self-paid vs friend-paid, settlements, group scoping, multi-friend roll-up |
| `test_jwt.py` | Access + refresh round-trip, bad signature, wrong alg, expiry, `resolve_user_id`, fail-fast in prod |
| `test_events.py` | RabbitMQ schema round-trip for every event type |
| `test_gateway_routing.py` | Every route prefix → correct upstream, 404 for unknowns, rate-limit window + per-user + expiry |

Run:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r tests/requirements.txt prometheus-fastapi-instrumentator
pytest
```

Expected: **43 passed**.

The suite is deliberately hermetic — no Mongo/Redis/RabbitMQ needed. Integration tests that spin up the real stack via Compose can be added under `tests/integration/`, but we've kept those out of the default run to avoid long CI times.

## Production checklist

Before cutting a real release:

- [ ] `JWT_SECRET` generated with `openssl rand -hex 48` and stored in AWS Secrets Manager.
- [ ] `CORS_ALLOW_ORIGINS` restricted to your real frontend domain(s).
- [ ] `RATE_LIMIT_PER_MINUTE` set to production value (120–300 per user).
- [ ] Docker Compose's host-port publishes for `mongo`/`redis`/`rabbitmq`/internal services are **removed or firewalled**; only the gateway is publicly reachable.
- [ ] Stripe keys are **live mode**, not `sk_test_*`.
- [ ] Webhook endpoint secret rotated (not the CLI value).
- [ ] Gemini key stored in Secrets Manager, not `.env`.
- [ ] Refresh-token rotation implemented (H-1).
- [ ] Signup rate-limited (H-2).
- [ ] Email verification / OTP in place (H-3).
- [ ] TLS terminated at ingress (cert-manager + Let's Encrypt) — the ingress manifest is ready.
- [ ] K8s NetworkPolicy applied (default deny; already in `k8s/fault-tolerance/network-policy.yaml`).
- [ ] K8s Secrets synced via External Secrets Operator from AWS Secrets Manager.
- [ ] Trivy scan passes on every built image (already wired into CI).
- [ ] Logs scrubbed for emails, IPs, and JWT content; use structured JSON + central collection.
- [ ] RabbitMQ and Redis credentials replaced with strong values; broker bound to in-cluster only.
- [ ] Pod `runAsNonRoot`, `readOnlyRootFilesystem` where possible (Dockerfiles already run as `app` user).
