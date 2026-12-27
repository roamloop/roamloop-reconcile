# One store, one inbox

The HTTP receiver only journals notifications. A separate worker reads the store and warehouse. An optional MCP process reads SQLite. It has no provider client. The simulator and training environments run outside these processes.

## Local integration

From `service/`, use Python 3.11+. The first two commands have no external dependencies. Installing SDKs may contact package indexes.

```sh
python3 -B examples/exercise.py
python3 -B -m unittest discover -q
python3 -m venv .venv
.venv/bin/python -m pip install '.[ingress,mcp]'
.venv/bin/python -B -m unittest discover -q
```

For a second client, install `@modelcontextprotocol/sdk@1.32.3` locally and run `node examples/agent.mjs .venv/bin/python` from here. The example starts an HTTP double and the readback server. It injects a 429 and checks that a connected agent drops the earlier result.

To attach an MCP client, set its working directory here, select the interpreter with the MCP extra and pass these arguments. The receiver must have already created this database. See the [HTTP fixture contract](CONTRACT.md) for how to start it.

```json
["-B","-m","roamloop_http","mcp","--fixture","--bindings","examples/bindings.json","--db","case01.sqlite"]
```

Use `order_status` for the queue and parcel summary, `check_cancel_clear` for the latest observation and `list_reviews` for unresolved cases. Example arguments are `{"order_id":"501","expected_generation":1}` for the check. A newer generation invalidates that check. A result expires five minutes after reading starts. All three tools read the same scoped database via read-only SQLite connections. Unbound IDs and invalid requests are tool errors.

## Deployment candidate

The Compose configuration starts the [Uvicorn](https://www.uvicorn.org/settings/) ASGI ingress and a poller under UID 10001. It publishes the receiver on host loopback only. Configure a TLS reverse proxy to preserve the exact body, forward one Content-Length and enforce request size, concurrency, timeout and rate limits. Do not expose the fixture server. The container has no MCP SDK or merchant file baked in.

Set `SHOP`, `CHANNEL` and an absolute `BINDINGS_PATH` pointing outside the checkout. The file must be readable by UID 10001. Store one dedicated signing secret as `SHOPIFY_WEBHOOK_SECRET` for the receiver. Provide `SHOPIFY_ACCESS_TOKEN` and `SHIPBOB_TOKEN` only to the worker. Inject them through the operator's secret manager. Do not print resolved Compose configuration with credentials present. A single local volume is shared by those two processes. Do not span nodes or use a network filesystem.

```sh
docker compose config --quiet
docker compose build
docker compose up receiver worker
```

The last step will perform real reads when work arrives. Confirm consent, provider access, versions, cancellation scope and the pre-approved line allocation independently first. No merchant request has been used to certify this candidate.

The worker takes one job at a time. It persists checkpoints before further reads. Repeated deliveries with one webhook ID are deduplicated. New deliveries immediately withdraw stale results. A 429 response schedules a retry. After the last attempt, a review stays visible. A worker killed during a scan may leave a 180-second lease. The replacement retains prior risks and records `interrupted_read`. An earlier scope change or completion cannot be cleared by a later partial response. Open the affected case in the actual systems before deciding what to tell the customer.

### Inspect a stalled read

Run `python3 -B -m examples.restart` from `service/` on POSIX with the pinned MCP package. It kills one local test worker and waits 181 seconds, using two fake providers. The first two observations show shipment 12 in `completed_seen` while `checked_at` is null. The replacement still sends the case to review even when both fresh reads now show cancellation. The field covers committed evidence for the order across generations. An empty list alone cannot establish cancellation.

`GET /healthz` answers `{"ok":true}` without consulting the database. It does not certify the worker or providers. Monitor worker exits, oldest waiting cases, disk, retries and reviews separately. Preserve the private database and unresolved case history across restarts. Use a local SQLite backup procedure and a retention period agreed with the operator. This release has no automatic retention job or in-place migration from pre-release stores.

For a single operator on the same host, mount the database and the same bindings read-only in a separate MCP process. Omit `--fixture` for a real inbox. Restrict the client to the operator who is allowed to view this store. Keep IDs, timestamps and review summaries inside that trust boundary.

The result describes a pair of observations. It does not order a cancellation or guarantee that nothing can ship later. Actual shipping blocks require admission control at the warehouse. This version covers full cancellations only, with a one-to-one unit map and a single warehouse order. No settlement or delivery proof is inferred.

[ASGI request messages](https://asgi.readthedocs.io/en/latest/specs/www.html) · [MCP tools](https://modelcontextprotocol.io/specification/latest/server/tools) · [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/)
