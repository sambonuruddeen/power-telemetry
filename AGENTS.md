# Power Telemetry Platform — Coding Agent Context

## 1. Project Overview

The Power Telemetry Platform is a backend service for collecting, processing, storing, and distributing real-time electricity generation and power-system telemetry.

It receives telemetry from an MQTT broker, normalizes data from different generation sources and equipment types, maintains the latest readings, persists historical records, and exposes the data through REST APIs and WebSockets.

The service is designed to support an independently developed web dashboard and potentially other authorized applications consuming power-system data.

The platform covers:
- Generation Companies (GenCos).
- Bilateral Generation Companies (Bilateral GenCos).
- Power stations and their associated generating units and electrical equipment.
- Station-level and equipment-level telemetry.
- Real-time monitoring and historical data retrieval.
- Station and equipment availability/status monitoring.

This is a backend telemetry service, not a dashboard application. The frontend is developed separately and consumes its APIs and real-time event stream.

## 2. Core Technology Stack

| Component | Technology | Responsibility |
|---|---|---|
| Backend API | Python / FastAPI | REST endpoints and WebSocket connections |
| MQTT client | Paho MQTT | Receiving telemetry from the broker |
| Message broker | MQTT over TLS | External telemetry ingestion |
| Cache and messaging | Redis | Latest state, Pub/Sub and transient data |
| Database | PostgreSQL | Persistent telemetry and application records |
| Database driver | asyncpg | Asynchronous PostgreSQL access |
| Deployment | Docker Compose | Containerized service deployment |
| API documentation | FastAPI / OpenAPI | API discovery and documentation |

The service runs on a Linux server and is deployed using Docker Compose.

## 3. High-Level Architecture

The application consists of the following logical components:

### A. MQTT Ingestion Worker

Responsible for:
- Connecting to the external MQTT broker using TLS.
- Authenticating with the configured broker credentials.
- Validating the broker certificate using the supplied CA certificate.
- Subscribing to configured telemetry topics.
- Receiving incoming messages.
- Identifying the applicable station and equipment using configurable topic mappings.
- Passing received payloads to the normalization and processing pipeline.

The MQTT callback should remain lightweight. Avoid performing slow database operations directly inside the callback.

### B. Telemetry Normalization

Different telemetry sources may use different topic structures and payload formats.

The normalization layer converts incoming messages into a consistent internal representation.

It must support:
- Station-level readings.
- Generating unit readings.
- Transmission line readings.
- Transformer readings.
- Other supported electrical equipment.

Payloads may contain arrays such as:
- `units`
- `lines`
- `transformers`

Measurement objects may include:
- `pd`
- `td`
- `gd`
- `d`

The exact interpretation of these objects should follow the source payload structure and existing project mappings. Do not assume every source uses identical measurement structures.

#### Measurement normalization

Normalize known measurement names as follows:

| Source field/unit | Internal field |
|---|---|
| `mw` | `active_power_mw` |
| `A` | `current_a` |
| `V` | `voltage_v` |
| `mvar` | `reactive_power_mvar` |
| `pf` | `power_factor` |
| `f` | `frequency_hz` |
| `tdd` | `tdd` |
| `thdv` | `thdv` |
| `thdia` | `thdia` |
| `thdib` | `thdib` |
| `thdic` | `thdic` |

Normalization rules:
- Convert numeric strings into numeric values.
- Convert `"nan"` and equivalent invalid numeric representations into `null`.
- Preserve negative measurements where supplied.
- Do not silently modify suspicious readings.
- Retain relevant source metadata.
- Preserve the original MQTT topic and raw payload for traceability.

### C. Station and Equipment Registry

The service must maintain configurable mappings between MQTT topics, stations, and equipment.

Important requirements:
- MQTT topic structures are inconsistent across sources.
- Do not assume station IDs, organization IDs, or equipment IDs always occur at fixed topic positions.
- Use configurable topic mappings and registry records.
- Station identity and classification must come from configured metadata, not guesses based on topic names or payload structure.
- Support both GenCo and Bilateral GenCo classifications.

The classification of stations is metadata-driven. The configured station registry determines whether a station is a GenCo or Bilateral GenCo.

Do not hardcode classification rules into the ingestion logic.

### D. Redis

Redis serves two primary purposes:

**Latest-state storage**
- Maintain the latest known telemetry for stations and equipment.
- Allow REST endpoints to retrieve current readings efficiently.
- Support status monitoring and other real-time application operations.

**Real-time event distribution**
- Publish telemetry events through the Redis channel:

`telemetry:events`

- Distribute events to connected WebSocket clients.
- Support other event types as the application evolves.

Redis Pub/Sub is transient and does not guarantee delivery to disconnected subscribers. PostgreSQL persistence must not depend on WebSocket delivery or Redis Pub/Sub consumers.

### E. PostgreSQL Persistence

PostgreSQL is the persistent storage layer.

It should retain:
- Station and equipment metadata.
- Topic mappings.
- Telemetry readings and historical records.
- Device/station status information.
- Other operational records required by the application.

The ingestion and persistence processes should be decoupled. Use asynchronous processing, queues, or batching where appropriate to avoid blocking MQTT message reception.

MQTT QoS 1 provides at-least-once delivery, so duplicate messages are possible. Persistence should account for duplicate or repeated readings where appropriate.

### F. Status Monitor

The status-monitor process tracks the availability of stations and equipment based on incoming telemetry and configured monitoring rules.

It should:
- Identify when telemetry has stopped arriving within the expected interval.
- Update station/equipment status.
- Publish relevant status events where supported.
- Distinguish between missing telemetry and an actual confirmed equipment outage.

A disconnected dashboard client must never cause a station to be marked offline.

### G. Persistence Worker

The persistence worker handles writing processed telemetry into PostgreSQL.

It should:
- Consume the appropriate internal processing queue or data source.
- Batch writes where practical.
- Handle transient database errors.
- Avoid losing readings during temporary database interruptions.
- Keep database persistence independent of WebSocket clients.

## 4. Data and Timestamp Handling

Incoming telemetry may contain a source timestamp field named `t`.

In some cases, this field represents only a time of day and does not include a complete date or timezone.

Therefore:
- Preserve the original source timestamp as `source_time`.
- Record the server reception timestamp as `received_at`.
- Use UTC for `received_at`.
- Do not incorrectly interpret a time-only source value as a complete UTC timestamp.
- Use `received_at` as the authoritative timestamp for ingestion freshness and monitoring unless a reliable source timestamp is available.

Keep the raw payload available for troubleshooting and auditability.

## 5. REST API

The REST API is the primary interface for retrieving application data and historical records.

The following endpoint structures are architectural targets or examples; verify the actual registered routes before modifying or documenting them as implemented.

Potential endpoint groups include:

| Endpoint | Purpose |
|---|---|
| `/api/v1/organizations` | Retrieve organizations |
| `/api/v1/locations` | Retrieve locations |
| `/api/v1/stations` | Retrieve stations |
| `/api/v1/stations/{station_id}` | Retrieve station details |
| `/api/v1/stations/{station_id}/latest` | Retrieve latest station telemetry |
| `/api/v1/stations/{station_id}/history` | Retrieve historical readings |
| `/api/v1/stations/{station_id}/status` | Retrieve station status |
| `/api/v1/telemetry/summary` | Retrieve aggregated telemetry |
| `/docs` | Interactive API documentation |

The REST API should support the frontend's need for:
- Initial dashboard loading.
- Latest station and equipment readings.
- Historical charts.
- Station and equipment details.
- Generation summaries.
- Status and availability information.

Where appropriate, latest-state endpoints should read from Redis rather than querying large historical telemetry tables.

All endpoints must enforce authentication and appropriate authorization.

## 6. WebSocket Real-Time Interface

The WebSocket endpoint distributes live telemetry and status events to frontend clients.

The current implementation uses:

`/ws`

If mounted under an API router with the `/api/v1` prefix, the resulting endpoint is:

`/api/v1/ws`

Verify the actual router registration before relying on this URL.

### Authentication

The current implementation uses one-time WebSocket tickets.

The expected connection URL is:

`ws://SERVER_IP:2000/api/v1/ws?ticket=ONE_TIME_TICKET`

The WebSocket endpoint:
1. Reads the ticket from the query parameters.
2. Checks Redis for `ws-ticket:{ticket}`.
3. Uses Redis `GETDEL` to consume the ticket.
4. Rejects missing, invalid, or already-consumed tickets with close code `4401`.
5. Accepts the connection only after successful authentication.

The ticket-generation endpoint is a separate API responsibility. Its implementation must be verified in the project.

The frontend must request a new ticket for every new WebSocket connection. Tickets must not be reused.

### Origin validation

The current implementation checks the request's `Origin` header against `settings.allowed_origins`.

Connections with an unapproved origin are rejected with close code `4403`.

Remember that Origin validation is not a substitute for authentication or authorization.

### Supported WebSocket commands

The current implementation supports the following client messages.

**Subscribe**

```json
{
  "action": "subscribe",
  "filters": {
    "station_id": "ST001",
    "classification": "GenCo"
  }
}
```

Both filters are optional.

**Unsubscribe**

```json
{
  "action": "unsubscribe"
}
```

Clears the active filters.

**Ping**

```json
{
  "action": "ping"
}
```

The server responds with:

```json
{
  "event": "pong",
  "data": {}
}
```

Unsupported actions return an error event.

### Connection events

After successful authentication, the server sends:

```json
{
  "event": "connection.ready",
  "data": {
    "message": "Connected",
    "supported_filters": [
      "station_id",
      "classification"
    ]
  }
}
```

After a subscription change, the server sends:

```json
{
  "event": "subscription.updated",
  "data": {
    "station_id": "ST001",
    "classification": "GenCo"
  }
}
```

These are based on the current WebSocket implementation.

### Telemetry events

The WebSocket subscribes to the Redis channel:

`telemetry:events`

It reads published messages, applies the client's station and classification filters, and forwards matching events.

The intended event types include:

- `telemetry.updated`
- `device.online`
- `device.offline`
- `alert.triggered`

Verify the actual event publisher and payload schemas before changing frontend integration contracts.

The WebSocket implementation currently performs filtering in Python after receiving events from the shared Redis channel.

For larger deployments, consider more efficient routing and filtering strategies.

## 7. Dashboard Data Synchronization

The frontend must use REST and WebSockets together.

**Initial loading**
1. Authenticate the user.
2. Retrieve the initial dashboard data through REST.
3. Obtain a WebSocket ticket.
4. Establish the WebSocket connection.
5. Wait for `connection.ready`.
6. Subscribe to the relevant station or classification filters.
7. Apply incoming events to the existing frontend state.

**Continuous updates**

When a `telemetry.updated` event arrives:
- Identify the affected station and equipment.
- Update only the relevant frontend state.
- Preserve unrelated station data.
- Update the last-received timestamp.
- Avoid reloading the entire dashboard for every event.

**Reconnection**

If the WebSocket disconnects:
1. Detect the disconnection.
2. Request a fresh one-time ticket.
3. Re-establish the connection.
4. Wait for `connection.ready`.
5. Restore the previous subscriptions.
6. Fetch the latest telemetry through REST.
7. Reconcile the dashboard state with the latest server state.

This recovery step is necessary because Redis Pub/Sub does not retain messages for disconnected clients.

### Data freshness

The dashboard should distinguish between:
- Live: recent telemetry is arriving.
- Stale: no new telemetry has arrived within the expected interval.
- Offline: the backend has determined that the station/equipment is offline.
- Reconnecting: the WebSocket connection is being restored.

Do not confuse a WebSocket connection failure with a station outage.

Use `received_at` to calculate data freshness.

## 8. Deployment Architecture

The application is deployed using Docker Compose.

The main services are:

| Container | Responsibility |
|---|---|
| `postgres` | PostgreSQL database |
| `redis` | Cache and messaging |
| `api` | FastAPI application |
| `mqtt-ingestor` | MQTT telemetry ingestion |
| `status-monitor` | Station/equipment status monitoring |
| `persistor` | Database persistence |

The API container listens internally on port `8000`. The host exposes it on port `2000`.

The current API deployment is intended to be accessible directly through the server IP.

PostgreSQL and Redis should remain private and should not be exposed publicly.

The MQTT CA certificate is located at:

`secrets/NISO_CA.crt`

The container must mount it read-only at the configured application path, and the MQTT client must use the corresponding `MQTT_CA_CERT` environment variable.

### Environment configuration

The `.env` file contains application configuration, including:
- Database connection details.
- Redis connection details.
- MQTT broker connection settings.
- MQTT credentials.
- MQTT CA certificate path.
- Allowed frontend origins.
- Authentication and security settings.

Never commit production secrets or expose credentials in logs.

Use consistent PostgreSQL credentials across the Compose configuration and application database URL.

## 9. Important Engineering Rules

When modifying the application, observe the following:

1. Preserve the separation between MQTT ingestion, normalization, persistence, API serving, and status monitoring.
2. Do not block MQTT callbacks with database operations.
3. Do not make WebSocket delivery a dependency for database persistence.
4. Do not assume fixed MQTT topic structures.
5. Do not infer station classification from topic names or payloads.
6. Preserve raw source data for traceability.
7. Normalize numeric measurements consistently.
8. Preserve negative measurements and convert invalid numeric values to `null`.
9. Use UTC for server-generated timestamps.
10. Account for duplicate MQTT messages.
11. Validate all external input.
12. Enforce authentication and authorization on REST and WebSocket access.
13. Keep PostgreSQL and Redis private.
14. Use structured logging and meaningful error handling.
15. Avoid breaking existing API and WebSocket contracts without coordinating corresponding frontend changes.
16. Use migrations or the project's established schema-management process for database changes.
17. Do not introduce unnecessary complexity or duplicate existing functionality.

## 10. Known Implementation Considerations

The following items should be verified against the current source code before making changes:

- The exact registered REST and WebSocket routes.
- The WebSocket ticket-generation endpoint and its expiry policy.
- The actual telemetry event payload schema and publishing implementation.
- The complete station and equipment registry structure.
- The actual persistence queue or batching mechanism.
- The current database migration and table-creation process.
- The authorization rules for station and classification subscriptions.

A previous deployment encountered PostgreSQL errors indicating that the following tables did not exist:

- `topic_mappings`
- `device_status`

The affected status-monitor and persistence processes were unable to query those tables.

Investigate whether migrations are missing or whether SQLAlchemy models are not being imported into metadata before table creation. Do not resolve this by blindly creating duplicate tables or bypassing the established migration process.

The API was subsequently reported to start successfully, and authenticated REST access to `/api/v1/stations` was confirmed. Verify current container health and database state before assuming the earlier issues are resolved.

## 11. Development Approach for the Coding Agent

Before implementing a feature or changing existing behavior:

1. Inspect the repository structure.
2. Read the relevant modules and configuration.
3. Trace the existing data flow from MQTT ingestion through normalization, Redis, persistence, REST, and WebSocket distribution.
4. Identify existing models, schemas, migrations, services, and event contracts.
5. Reuse established project conventions.
6. Identify dependencies and potential effects on other workers.
7. Implement the smallest coherent change.
8. Add or update tests.
9. Validate the change against the actual application configuration and deployment setup.
10. Document any changed API or event contracts.

Do not assume that architectural suggestions in this document are already implemented. The repository's actual source code is the authority for current implementation details.

## 12. Overall Objective

Maintain a reliable, secure, and scalable real-time power telemetry backend.

The platform should reliably collect readings from multiple generation sources, normalize heterogeneous telemetry, maintain the latest available state, persist historical information, expose useful REST endpoints, and distribute live updates to authorized consumers.

Prioritize data correctness, traceability, reliable persistence, clear API contracts, and consistent real-time dashboard synchronization over unnecessary architectural complexity.