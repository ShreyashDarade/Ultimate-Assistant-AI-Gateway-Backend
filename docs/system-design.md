# System design

How the gateway is built to scale, stay up and be changed safely. The traffic and
availability figures are **planning assumptions**, not measurements. Replace them when you
have real numbers; the arithmetic is shown so the rest can be redone.

## 1. Requirements

**What it does**

- A user adds their own provider API keys. The gateway lists the models those keys can use.
- Chat (JSON, SSE, WebSocket), images, speech, transcription, embeddings and video through one API.
- Fails over to another model or provider when one fails.
- Apps connect with a gateway key, natively or as if it were OpenAI.
- Keeps conversations, files, usage and cost per user.

**How well it must do it**

| Target | Assumption |
|---|---|
| Daily active users | 10,000, each making 20 requests |
| Availability | 99.9% (43 minutes of downtime a month), excluding provider outages |
| Latency added by the gateway | Under 500 ms at the 95th percentile, excluding the provider's own time |
| Data loss on database failure (RPO) | 5 minutes at most |
| Time to recover (RTO) | 15 minutes at most |

## 2. Load estimate

| Quantity | Calculation | Result |
|---|---|---|
| Average requests | 10,000 × 20 / 86,400 s | 2.3 per second |
| Peak requests | 5 × average | 12 per second |
| Requests in flight at peak | 12 per second × 5 s per model call | 60 |
| Messages stored | 200,000 × 2 × 2 KB | 0.8 GB a day, 290 GB a year |
| Files stored | 2% of requests × 2 MB | 8 GB a day, 3 TB a year (S3) |
| Redis memory | 10,000 model lists × 15 KB + 1 hour of cached replies | Under 1 GB |

The load is dominated by **waiting for providers**, not by computing. So the design goal is to
hold many slow requests cheaply, above all without holding a database connection for each.

## 3. Overview

```mermaid
flowchart LR
    client[Client] --> lb[Load balancer]
    lb --> api[API pods, 3 to 8]
    api --> redis[(Redis)]
    api --> primary[(Postgres primary)]
    primary -. replication .-> replica[(Postgres standby)]
    api -- usage reports --> replica
    api --> s3[(S3)]
    api --> providers[Model providers]
    redis -- job queue --> worker[Worker pods, 2]
    worker --> providers
    worker --> primary
    prometheus[Prometheus] -. scrapes .-> api
    prometheus -. scrapes .-> worker
```

API pods keep no state, so any pod can serve any request and any pod can be lost.

## 4. Key decisions

### Models come from the user's key

1. `POST /keys` asks the provider what the key can use. A rejected key is not stored.
2. The list is cached in Redis per key for 10 minutes. `GET /models?refresh=true` asks again.
3. A model that answers 403 or 404 for a key is hidden for that key for one hour.
4. Models are also hidden while an administrator has disabled the provider or its circuit is open.
5. Routing chooses only from this list, so defaults are always models the key can call.

If a valid key is not allowed to list models, the list is empty and says why. Chat still works
using the built-in defaults.

### Database

- **Connections.** Each process holds at most 10. No connection is held during a provider call:
  in a local test, one process served 40 simultaneous 1.5-second chats in 1.9 seconds on 2
  connections.
- **Limit.** 8 API pods × 2 processes × 10, plus one extra pod during a rollout, plus 3 workers
  × 10 = 210. Set `max_connections` to at least 250. Beyond that, add PgBouncer.
- **Scaling order.** A larger primary first. Then read replicas: usage reports already use
  `DATABASE_REPLICA_URL`. Then partition `messages` and `usage` by month. Shard by `user_id`
  last; every large table except `messages` already carries it.
- **Schema.** Liquibase only. The app never alters tables.

### Limits, budgets and usage

Every model call goes through one gate, `UsageMeter`, inside the router. No feature can skip it.

1. **Before:** the plan's token allowance is checked, and the likely cost is reserved in Redis.
2. **After:** the real cost replaces the reservation, and a row is written to `usage`.
3. **If the provider fails:** the reservation is returned. **If the client leaves** part-way
   through a stream, the provider call is stopped and what was sent is charged.

The database is the source of truth. The Redis counter is rebuilt from it every hour, which also
clears anything a crashed process left reserved. A crash can therefore lose the record of the
calls that process was running, but nothing more.

**Whose budget?** Every limit that applies has to have room, and all are reserved in one step:

| Call made with | Counts towards |
|---|---|
| A login | The user's budget |
| A gateway key | The key's budget and the user's budget |
| A team's gateway key | The key's budget and the team's budget, not the member's |

### Gateway keys

- 256 random bits, stored only as a SHA-256 hash. The key is shown once.
- They reach model endpoints only. A leaked key can spend its budget, but cannot read conversations
  or files, or create more keys.
- Looked up in the database at most once a minute. Revoking one takes effect at once.

### Guardrails

Checks run in the gateway before a request leaves and before a reply is returned. Streams hold
back the last few words, because a card number can be split over two pieces. What was matched is
counted, but never logged. The rules are patterns: they catch common cases, not every one.

### Audit log

Written to Postgres in the same transaction as the change it describes. Failed attempts are saved
too. Behind a load balancer, set `FORWARDED_ALLOW_IPS` to the balancer's address range; otherwise
every entry shows the balancer's IP. There is no automatic deletion: decide how long to keep it.

### Cache

| Data | Where | Lifetime | Removed early by |
|---|---|---|---|
| Replies at temperature 0 | Redis, per user | 1 hour | `bypass_cache` skips it |
| Model lists | Redis, per key | 10 minutes | `refresh=true`, or a 401 from the provider |
| Decrypted provider keys | Process memory only | 60 seconds | Adding or deleting a key |

### Background jobs

Video takes minutes, so the API queues it in Redis and returns a job id. Workers scale separately
from the API. Job status is visible only to its owner and is kept for 24 hours. A job
interrupted by a worker crash runs again, so a provider can be charged twice for it.

### Provider failures

- Transient errors are retried with backoff. Then up to 5 candidates are tried, other providers first.
- The circuit breaker is shared through Redis: 5 failures pause a provider for 30 seconds.
- A 429 is not counted as a failure. It is one user's quota, and must not cut off everyone else.

## 5. Redundancy

| Part | In production | If one fails |
|---|---|---|
| API | 3 to 8 pods across zones, disruption budget | Others keep serving |
| Worker | 2 pods, disruption budget | The other takes the queue |
| Postgres | **Managed, multi-zone**, point-in-time recovery | Standby is promoted |
| Redis | **Managed, multi-zone** | Replica is promoted; short 503 until then |
| Files | S3 | Handled by S3 |

Postgres and Redis are not in the Kubernetes files. You must provide managed, multi-zone
instances; the availability target depends on it. `docker-compose.yml` runs one of each and is
for development only.

## 6. Monitoring

- `/health/live`: the process runs. `/health/ready`: Postgres and Redis answer, otherwise 503.
- `/metrics` on the API (all processes added up) and on port 9100 of the worker.
- `deploy/monitoring/alert-rules.yml` alerts on instances down, dependencies down, error rate,
  latency, provider failures, open circuits and queue backlog.
- Notifications need an Alertmanager receiver for your team's channel. None is configured.
- Logs are JSON in production with a request id. Traces go to `OTEL_EXPORTER_ENDPOINT` if set.

## 7. Deployment

`make deploy IMAGE=registry/gateway:<tag>`

1. A job applies database changes, using the changelog inside the image being deployed.
2. If it succeeds, pods are replaced one at a time. A new pod gets traffic only when ready.
3. If pods are not ready within 5 minutes, the rollout is undone automatically.

`make rollback` returns to the previous version by hand. It does not undo database changes, so
every change must work with the previous version: add first, remove in a later release.

First-time setup needs two secrets: `gateway-env` (the values in `.env.example`) and
`gateway-migration-env` (`LIQUIBASE_COMMAND_URL`, `LIQUIBASE_COMMAND_USERNAME`,
`LIQUIBASE_COMMAND_PASSWORD`).

## 8. Trade-offs

| Choice | Gain | Cost |
|---|---|---|
| One application, not microservices | Simple to run and change | Features scale together |
| Redis for cache, limits, circuits and queue | One system to operate | Redis down means the API is not ready |
| Reply stored after the provider answers | No connection held while waiting | A failed request leaves no history |
| Model lists cached for 10 minutes | Fast, few provider calls | A newly granted model can take 10 minutes to show |

## 9. Known limits

| Limit | What to do about it |
|---|---|
| Login and registration have no limit per IP address | Set one at the load balancer. An account does lock after 5 wrong passwords |
| Guardrails match patterns | For high-risk use, add a moderation model |
| Costs are estimates | Compare with the providers' invoices every month |
| Provider keys belong to one person, not to a team | Use a shared account if the team needs shared provider keys |

**Revisit when** peak load passes 100 requests per second, the database passes 500 GB, or users
need a second region.
 