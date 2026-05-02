# Contributing to TrackSplitAI

Thanks for taking the time. This doc covers the workflow, test bar, security
hygiene, and review expectations.

## Setup

```bash
cp .env.example .env       # fill in real secrets — never commit .env
docker compose up --build  # mongo / redis / rabbitmq + every service
```

Frontend dev:

```bash
cd frontend && npm install && npm run dev
```

Run the unit test suite (no Docker required):

```bash
PYTHONPATH=. pytest tests -q
```

## Branch + commit conventions

- `feat/<short-desc>` for new features.
- `fix/<short-desc>` for bug fixes.
- `chore/<short-desc>` for non-functional changes.
- One concern per PR; smaller PRs land faster.
- Use [Conventional Commits](https://www.conventionalcommits.org) (`feat:`,
  `fix:`, `chore:`, `refactor:`, `docs:`, `test:`).

## Pull request checklist

Before requesting review:

- [ ] Tests added or updated for the change.
- [ ] `pytest tests -q` passes locally.
- [ ] `ruff check` is clean for files you touched.
- [ ] Frontend: `npm run lint && npm run build` passes.
- [ ] No secrets in code, env files, fixtures, or test logs.
- [ ] If a route is added: rate-limiting strategy is explicit (default
      is per-user 120/min in the gateway).
- [ ] If a new event type is added: schema is in
      [shared/events/schemas.py](shared/events/schemas.py) AND consumers
      are idempotent (use `seen_event(event_id)`).
- [ ] If a Pro-gated endpoint: relies on the JWT `is_pro` claim first,
      with the cached HTTP fallback (don't hit user-service per request).
- [ ] If touching balance / split logic: `tests/test_splits.py` and
      `tests/test_balances.py` still pass.
- [ ] If a new external dependency: added to the relevant
      `requirements.txt` (NOT a global file).

## Security

- **Secrets** never go in code, `.env.example`, fixtures, screenshots, or
  PR descriptions. The convention is `your-...` placeholders.
- **JWT secrets** must be ≥ 32 random bytes in production. Production
  startup hard-fails without one (see
  [shared/utils/jwt_util.py](shared/utils/jwt_util.py)).
- **User input** that ends up in a Mongo query: use Pydantic, not string
  concatenation. Regex inputs MUST be escaped + anchored
  ([services/user-service/app/main.py](services/user-service/app/main.py)
  is the reference).
- **External calls** (Gemini, Stripe, SMTP) must go through a circuit
  breaker or retry-with-backoff. Reference: `_gemini` in the AI service.
- **Webhooks** verify signatures + dedupe on provider event id.

## Architecture rules

- Each service owns its own collections — no cross-service Mongo writes.
- Cross-service communication is event-driven over RabbitMQ unless it's
  a synchronous read (and even then, prefer a JWT claim or Redis cache
  over a fan-out HTTP call).
- The gateway is the only public surface. Internal services trust the
  `x-user-id` header set by the gateway after JWT validation, gated by
  NetworkPolicy ([k8s/fault-tolerance/network-policy.yaml](k8s/fault-tolerance/network-policy.yaml)).

## Reporting vulnerabilities

Open a private security advisory on GitHub or email security@tracksplitai.com
(do not file a public issue). See [SECURITY.md](SECURITY.md).
