# Backend API performance review

Date: 2026-12-09

This review covers the registered REST and WebSocket routes, their SQL/Redis access paths, the ingestion workers that feed them, the database schema/indexes, and the Docker Compose runtime. Existing telemetry normalization and API/WebSocket payload contracts are treated as fixed.

## Scope and current inventory

REST routes:

| Route | Main work | Current data source |
|---|---|---|
| `GET /health` | Redis ping | Redis |
| `GET /organizations` | Group/count stations | PostgreSQL aggregate |
| `GET /stations` | Filter stations, load equipment, build catalog, ETag | PostgreSQL, Python |
| `POST /stations` | Insert station | PostgreSQL |
| `POST /topics` | Validate station and insert mapping | PostgreSQL |
| `GET /stations/{id}` | Resolve station and load mappings | PostgreSQL |
| `GET /stations/{id}/latest` | Read station hash, PostgreSQL fallback | Redis, PostgreSQL |
| `GET /readings/latest` | Load catalog, batch Redis hashes, PostgreSQL cache misses, canonicalize | Redis, PostgreSQL, Python |
| `GET /readings/history` | Load equipment, bucket readings, align response | PostgreSQL, Python |
| `GET /stations/{id}/history` | Raw paginated history | PostgreSQL |
| `GET /stations/{id}/status` | Resolve station and status row | PostgreSQL |
| `GET /telemetry/summary` | Count stations by classification | PostgreSQL aggregate |
| `GET /admin/unknown-topics` | Return recent unknown topics | PostgreSQL |
| `POST /ws-ticket` | Generate one-time Redis ticket | Redis |

WebSocket:

| Route | Main work |
|---|---|
| `WS /ws` (mounted as `/api/v1/ws`) | One Redis Pub/Sub subscription per client, Python-side filtering, JSON forwarding |

## Findings and prioritization

### P0 — validate before production tuning

1. No production latency, database-time, Redis-time, error-rate, or concurrency metrics are currently recorded. The proposed p95 targets cannot be accepted or rejected until request instrumentation and a representative load profile exist.
2. No database query plans or production cardinalities were available in this checkout. Index and partition decisions therefore remain hypotheses until `EXPLAIN (ANALYZE, BUFFERS)` is captured against a representative database.

### P1 — high impact

1. History bucketing previously selected every matching reading and performed the reduction in Python. This scales with raw telemetry volume rather than requested output size. The fleet history route now uses PostgreSQL windowing to retain the latest row per equipment/bucket before returning to Python.
2. API history responses previously fetched the complete ORM row, including `raw_payload`, although the response does not expose it. The raw history and single-station latest fallback now select only response columns.
3. The persistor performs multiple lookups and one commit per normalized record. At telemetry volume, this is likely to dominate PostgreSQL load and commit latency. The next implementation step should use a mapping/equipment cache plus conflict-safe upserts and bounded batch transactions, with duplicate-delivery tests.
4. `GET /readings/latest` reads one Redis hash per station in a pipeline, then queries PostgreSQL for cache misses. This is acceptable for a modest fleet but response size and Redis command count grow linearly with station count. Measure this route against the expected fleet size before introducing a second denormalized global snapshot.
5. WebSocket clients each receive the full Redis Pub/Sub stream and filter in Python. This is correct for the current contract but CPU and Redis connection usage grow with connected clients and event rate. A larger deployment should use routing/sharded channels or a subscription registry only after fan-out is measured.

### P2 — medium impact

1. The status monitor selected stale rows and then performed one station lookup per row. It now joins station metadata in the initial query, removing that N+1 pattern.
2. The summary route loaded 500 full telemetry rows and never used them. That query has been removed; the route now performs only the two required station aggregates.
3. PostgreSQL pool sizes were hard-coded in code even though API, persistor, and status-monitor processes all import the same engine module. Pool size, overflow, and timeout are now configurable through `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, and `DB_POOL_TIMEOUT_SECONDS`. These must be sized against PostgreSQL `max_connections` and the number of service processes.
4. Station catalog ETags are computed after loading and serializing the complete catalog on every request. The response is already private and cacheable, so the next safe improvement is a version/invalidation key maintained on registry writes, while retaining the current body/ETag contract.
5. Substring `ILIKE '%...%'` filters on station name/location cannot use ordinary B-tree indexes efficiently. Add `pg_trgm` indexes only if request measurements show these filters are a real workload.

### P3 — longer-term scale work

1. Add database-level aggregate history views/materialized rollups after confirming bucket semantics, timezone behavior, and whether “latest in bucket” is sufficient for every metric.
2. Evaluate time-based partitioning for `telemetry_readings` after retention, archival, and migration procedures are defined.
3. Replace offset pagination for very deep raw-history browsing with a keyset cursor (`received_at`, `id`) if clients need to page through large ranges.
4. Add a documented load-test scenario covering catalog load, fleet snapshot, concurrent history requests, ticket creation, and WebSocket fan-out/reconnect.

## Implemented in this review

- Push fleet-history latest-per-bucket reduction into PostgreSQL using `row_number()` partitioned by equipment and bucket.
- Keep the existing bucket anchoring, latest-reading selection, and null silent-bucket behavior.
- Avoid selecting `raw_payload` for station latest fallback and raw station history responses.
- Add deterministic `received_at, id` ordering for those response queries.
- Remove the unused telemetry read from the summary endpoint.
- Eliminate the status-monitor station lookup inside its stale-row loop.
- Make SQLAlchemy pool sizing configurable.
- Add request-level performance logs with route template, status, duration, and response size; response bodies and API keys are not logged.
- Project only the fields needed by the fleet latest PostgreSQL fallback.
- Batch status-offline Redis publishes in one non-transactional pipeline without changing event payloads.

## Validation status

The history query compiles for the PostgreSQL dialect. A focused boundary check preserved the existing alignment behavior: readings before the five-minute boundary, exactly on the boundary, and at the requested end produced the expected latest values in successive buckets. PostgreSQL window ordering is deterministic by `received_at DESC, id DESC`, and the existing Python response builder still creates null-filled buckets.

The repository test suite passes with `PYTHONPATH=. pytest -q`: 19 tests passed. `compileall` also passed and editor diagnostics report no errors. A live PostgreSQL/Redis integration test, `EXPLAIN (ANALYZE, BUFFERS)`, and load test are still required before deployment approval.

## Deployment-gate review of the persistor

The following gaps were found and addressed in the persistor implementation:

1. `ingest_event_id` now uses an internal stable key derived from topic, MQTT packet ID, payload digest, and normalized-record index. The existing unique constraint now covers repeated delivery of the same MQTT packet without changing API/event payloads.
2. Equipment, unknown-topic, telemetry, and device-status writes now use PostgreSQL conflict-safe upserts.
3. Stream batches are processed in one outer transaction with per-record savepoints. A failed record rolls back independently while successful records can commit together.
4. Failed records now retry with bounded attempts and move to a dead-letter stream after the configured limit.
5. MQTT enqueue measures consumer-group backlog (pending entries plus unread lag), not total retained stream length. Before the stream reaches its physical max length, it trims only the acknowledged prefix before the oldest pending entry (or before the group's last-delivered ID when there are no pending entries). It rejects enqueueing if backlog or physical capacity remains over its threshold, avoiding trimming unprocessed entries while allowing old acknowledged entries to be reclaimed.
6. Consumer-group pending entries remain recoverable through `XAUTOCLAIM`; batch size is configurable and bounded.

Remaining operational requirement: configure alerts for backpressure, pending-entry age, dead-letter growth, and stream length, and validate the retention threshold against the maximum restart window.

Approval status: code-level gaps are closed and the focused suite passes; production approval still requires PostgreSQL/Redis integration tests, load tests, and operational alerting for backlog/dead-letter/backpressure conditions.

## Next prioritized implementation backlog

1. Extend request metrics with DB duration, Redis duration, and in-flight count; the current middleware records route, status, total duration, and response bytes without logging payloads or API keys.
2. Add PostgreSQL integration tests for timezone/DST, tie ordering, conflict races, transaction rollback, and dead-letter behavior.
3. Measure stream lag, commit latency, duplicate behavior, and exact-trim overhead under representative load.
4. Add a registry version key to invalidate the catalog cache/ETag without changing the response contract.
5. Run `EXPLAIN (ANALYZE, BUFFERS)` for all history/latest queries on representative data and compare against p50/p95/p99 load-test results.
6. Tune worker count and pool settings together. Do not increase Uvicorn workers independently of PostgreSQL connection-budget calculations.
