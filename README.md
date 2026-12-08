# Power Telemetry Platform

Python backend for ingesting power-station and bilateral telemetry from MQTT and exposing normalized data through REST and WebSockets. It intentionally does **not** contain a dashboard/frontend.

## Components

- **MQTT ingestor** (`app.ingestion.mqtt_worker`): MQTT over TLS, configurable topic subscriptions, JSON/non-JSON handling, normalization, Redis Streams enqueue, manual MQTT acknowledgement after Redis accepts the message.
- **Persistor** (`app.ingestion.persistence_worker`): consumes the Redis Stream, resolves topic mappings, creates equipment records, stores every normalized reading and raw payload in PostgreSQL, updates latest-state Redis hashes, and publishes live events.
- **FastAPI** (`app.main`): versioned REST API, one-time WebSocket ticket issuance, authenticated WebSocket endpoint, OpenAPI docs.
- **PostgreSQL**: station registry, topic mappings, equipment, telemetry history, unknown topics and communication status.
- **Redis**: durable-ish ingestion stream (AOF enabled in Compose), latest-state cache, live Pub/Sub, one-time WebSocket tickets.

## Quick start

1. Copy `.env.example` to `.env` and set real broker/database credentials, a strong API key and the allowed frontend origin.
2. Put the broker CA certificate at `./secrets/mqtt-ca.crt` if the broker uses a private CA. For a publicly trusted certificate, leave `MQTT_CA_CERT` empty and TLS certificate verification remains enabled.
3. Start services:

   ```bash
   docker compose up -d --build
   ```

4. Seed the 26 bilateral station records, the GenCo stations/topics in the supplied topic register, and the topic mappings that could be matched:

   ```bash
   docker compose exec api python -m scripts.seed_registry
   ```

5. Open `http://localhost:8000/docs`. The API is bound to localhost on the host; put Nginx/Caddy in front for public HTTPS/WSS. For production (`ENVIRONMENT=production`), run `docker compose exec api alembic upgrade head` before seeding; development mode auto-creates the schema.

The bilateral seed deliberately leaves uncertain topic mappings blank. It does not invent topic names for bilateral stations whose topics were not established by the sample. The GenCo seed reflects the supplied Power Stations MQTT Topics register. Add confirmed mappings through `POST /api/v1/topics` or directly through a controlled admin workflow.

## Runtime services

| Service | Responsibility |
|---|---|
| `api` | REST + WebSocket gateway |
| `mqtt-ingestor` | MQTT connection and Redis Stream enqueue |
| `persistor` | Redis Stream consumer and database writes |
| `status-monitor` | Marks stale stations offline and emits status events |
| `postgres` | Durable registry and telemetry history |
| `redis` | Stream, latest-state cache and event fan-out |

Do not expose PostgreSQL, Redis or MQTT publicly. Only expose the HTTPS reverse proxy. The frontend receives API credentials, never MQTT/database/Redis credentials.

## Data handling

- Station classification is metadata: `genco` or `bilateral_consumer`. It is not inferred from a topic or payload.
- Equipment types are normalized to `generator`, `line`, `transformer` or `station`.
- Payload arrays `units`, `lines`, and `transformers` are supported. Measurement objects `pd`, `td`, `gd`, and `d` are supported. Direct station-level measurements are also supported.
- Common keys normalize to `active_power_mw`, `current_a`, `voltage_kv`, `reactive_power_mvar`, `power_factor`, `frequency_hz`, and harmonic metrics.
- Numeric strings become numbers; `nan` becomes JSON null. Negative values are preserved. Out-of-range power factor and frequency values are flagged, not corrected.
- The original topic and complete raw payload are stored with each normalized record.
- `t` is stored as `source_time` only. Since it is commonly time-of-day without date/timezone, `received_at` (UTC) is the authoritative time index.
- Non-JSON `/error` payloads are retained as status-type telemetry, rather than discarded.

## API authentication

Send `X-API-Key: <key>` on REST requests. Configure keys as `API_KEYS=key1:read,history,admin;key2:read`. Scopes:

- `read`: station registry, latest readings, status, summary and WebSocket ticket
- `history`: historical telemetry
- `admin`: station/topic registration and unknown-topic review

Use a different key per frontend environment and consumer. Rotate/revoke keys by changing the environment and restarting the API. In production, use a secrets manager and a dedicated API-client/key table if self-service credential lifecycle is required.

## Public deployment

Terminate TLS at Nginx/Caddy. Proxy `/api/` and `/docs` to `127.0.0.1:8000`; proxy `/api/v1/ws` with HTTP/1.1 Upgrade headers. Restrict CORS to the exact frontend origins. Add rate limiting at the proxy. Do not expose ports 5432, 6379, 8883 to the public internet.

## Important production hardening before go-live

- Configure real broker topics, CA certificate and credentials; verify the broker supports the selected QoS and manual acknowledgements.
- Add a retry/dead-letter policy and operational alerting for Redis pending stream entries. The stream is persisted with Redis AOF, but Redis is not a substitute for a replicated durable message broker.
- Add database migrations to deployment pipeline; development mode currently auto-creates tables. Production mode does not auto-create schema.
- Set backup/restore policies for PostgreSQL and Redis AOF; test restore.
- Add TLS, rate limits, structured centralized logs, metrics and alerting.
- Confirm measurement units and engineering meaning of `mx`/`mvar`, `v`, `a`, `pd`, `td`, `gd` with the data publisher. The normalizer uses the apparent sample conventions; it does not perform unit conversions.
- Validate station/topic mappings, especially where the station's supplied location differs from the location segment in the MQTT topic.
- Confirm the meaning and format of `/status` and `/error` messages with the publisher.

## Current scope notes

This is an executable MVP foundation. Raw history is implemented. `1m`, `5m`, and `1h` aggregate queries return HTTP 501 until aggregation semantics and energy integration rules are confirmed. Energy (MWh) is not calculated by summing instantaneous MW samples. Fleet totals must be computed from the latest reading per equipment/station, not by summing an arbitrary window of historical messages.
