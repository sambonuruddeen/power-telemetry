# Frontend Integration Contract

Base URL: `http://178.104.216.236:2000/api/v1`

REST requests use `X-API-Key`. Server-generated timestamps are UTC ISO-8601 with an explicit `+00:00` offset. Canonical measurements are numbers or `null`; zero is valid and must not be treated as missing.

## 1. Canonical reading

Fleet latest and `telemetry.updated` WebSocket events use the same reading object:

```json
{
  "station_id": "kashimbila",
  "unit_id": "unit1",
  "ts": "2026-12-07T14:05:00+00:00",
  "mw": 9.57,
  "kv": 6.43,
  "mvar": 0.53,
  "pf": 0.998,
  "hz": 50.02,
  "tdd": 11.67,
  "thdv": 0.91,
  "thdia": 2.40,
  "thdib": 3.24,
  "thdic": 2.05
}
```

Measurements use fixed units: MW, kV, MVAr, PF and Hz. Harmonic keys are `tdd`, `thdv`, `thdia`, `thdib` and `thdic`; they are numbers when supplied by the device and otherwise `null`. PF is signed; values outside [-1, 1] are returned as `null`. Invalid/non-finite values are `null`. The original source payload remains stored for traceability. `ts` uses reception time because some source timestamps are time-only and have no reliable date or timezone.

## 2. Station and unit catalog

`GET /stations`

Returns `{ "server_time": "...", "stations": [...] }`. Each station has `id`, `name`, `classification`, `type`, `zone` and `units`. `classification` is `genco` or `bilateral_consumer`, from registry metadata. The public station `id` is its stable lowercase registry code. `type` is `gas`, `hydro`, `steam` or `other`. The response is ETag-cacheable.

Each equipment entry has `id`, `name`, `equipment_type`, `capacity_mw` and `nominal_kv`. GenCo entries are generators; bilateral-consumer entries include registered active equipment such as lines and transformers as well as generators. The current source CSVs do not contain a complete equipment inventory, capacity or nominal-voltage values. Rating fields remain null until authoritative metadata is configured; do not infer them from live readings or copy station totals onto equipment.

## 3. Fleet latest snapshot

`GET /readings/latest`

The response includes `station_classifications`, a map from public station ID to `genco` or `bilateral_consumer`, alongside the canonical `readings` array. Bilateral consumers may have readings for generators, lines and transformers. Look up `equipment_type` in the station catalog using `(station_id, unit_id)`; classification is intentionally not added to the canonical reading object.


## 4. Time-aligned history

`GET /readings/history?station_id=kashimbila&from=2026-12-06T14:06:00%2B01:00&to=2026-12-07T14:05:00%2B01:00&resolution=1`

`resolution` is in minutes and accepts `1`, `5`, `15`, `30` or `60`. Both timestamps must include an explicit offset. The maximum range is 31 days per request. The response includes `classification` (`genco` or `bilateral_consumer`), one same-length series array per metric and equipment item, plus `station_id`, `from`, `to` and `resolution_min`. Each item also includes `equipment_type`.

Buckets are anchored at the requested `from`; each bucket uses its latest reading, and missing buckets remain `null` (there is no carry-forward). There is no separate timestamps array: index `i` corresponds to `from + i * resolution_min`, with a possibly partial final bucket.



## 5. Communication status

`GET /stations/{station_id}/status`

Returns `online`, `offline` or `unknown`, the last-seen time, seconds since last message and last topic. The initial online threshold is configurable with `ONLINE_THRESHOLD_SECONDS`; tune it to the actual publication cadence per station.

## 6. Summary

`GET /telemetry/summary`

Returns station count and counts by classification. It deliberately does not publish a fleet MW total yet: correct totals require an agreed latest-reading selection rule, equipment inclusion/exclusion and direction/sign conventions.

## 7. WebSocket connection

First obtain a one-time ticket over authenticated HTTPS:

`POST /ws-ticket`

Response:

```json
{"ticket":"<one-time-ticket>","expires_in":60,"websocket_path":"/api/v1/ws"}
```

Connect to `wss://<telemetry-host>/api/v1/ws?ticket=<ticket>`. The ticket expires quickly and is consumed on first use. Do not put a long-lived API key in the WebSocket URL.

Server sends:

```json
{"event":"connection.ready","data":{"message":"Connected","supported_filters":["station_id","classification"]}}
```

Subscribe:

```json
{"action":"subscribe","filters":{"station_id":"pulkit-alloy-steel-ikorodu","classification":"bilateral_consumer"}}
```

Unsubscribe from all filters:

```json
{"action":"unsubscribe"}
```

Keepalive:

```json
{"action":"ping"}
```

Server response:

```json
{"event":"pong","data":{}}
```

Telemetry event:

```json
{
  "event":"telemetry.updated",
  "data": {
    "station_id":"phoenix-steel-ikorodu",
    "unit_id":"pt1",
    "ts":"2026-12-07T14:05:00+00:00",
    "mw":1.60,
    "kv":130.42,
    "mvar":-1.23,
    "pf":0.79,
    "hz":50.10,
    "tdd":11.67,
    "thdv":0.91,
    "thdia":2.40,
    "thdib":3.24,
    "thdic":2.05
  },
  "meta": {"classification":"bilateral_consumer"}
}
```

The `data` object is the canonical reading. `meta.classification` supports the classification subscription filter and is not part of the reading. WebSocket events are live notifications; use REST latest/history for initial state and recovery after disconnect. Redis Pub/Sub is not a historical event log.

## 8. Error handling

REST errors use FastAPI's standard `{"detail":"..."}` response. Relevant status codes include 401 (missing/invalid key), 403 (scope), 404 (unknown station), 409 (duplicate station code/topic), and 422 (invalid query/body, unsupported resolution, timezone-less history bounds).

## 9. Step-by-step dashboard loading

Use the API base URL from the top of this document. REST calls require `X-API-Key`; use a read-scoped key and do not ship an admin key in browser code.

### Step 1: Load the catalog

Call `GET /stations` once when the dashboard starts. Keep the returned stations and unit metadata in memory, keyed by each station's public `id`. The catalog includes `classification`; use `bilateral_consumer` to identify bilateral consumers. It is ETag-cacheable, so send the previous `ETag` as `If-None-Match` on later refreshes and reuse the cached body on `304 Not Modified`.

```js
const apiHeaders = { "X-API-Key": apiKey };
const catalogResponse = await fetch(`${API_BASE}/stations`, { headers: apiHeaders });
if (!catalogResponse.ok) throw new Error(`Catalog request failed: ${catalogResponse.status}`);
const catalog = await catalogResponse.json();
const stationsById = new Map(catalog.stations.map((station) => [station.id, station]));
```

### Step 2: Get a one-time WebSocket ticket

Call `POST /ws-ticket` with the same read-scoped API key. Use the returned ticket once; do not reuse it after a failed or closed connection.

```js
const ticketResponse = await fetch(`${API_BASE}/ws-ticket`, {
  method: "POST",
  headers: apiHeaders,
});
if (!ticketResponse.ok) throw new Error(`Ticket request failed: ${ticketResponse.status}`);
const { ticket } = await ticketResponse.json();
```

### Step 3: Connect and wait for readiness

Derive the WebSocket URL from `API_BASE`: `http` becomes `ws`, and `https` becomes `wss`; append `/ws?ticket=...` to the `/api/v1` base path. With the base URL at the top of this document, the path is `/api/v1/ws`. Wait for the `connection.ready` event before sending commands. Browser connections must also pass the server's allowed-Origin check.

```js
const wsUrl = new URL(`${API_BASE}/ws`);
wsUrl.protocol = wsUrl.protocol === "https:" ? "wss:" : "ws:";
wsUrl.searchParams.set("ticket", ticket);
const socket = new WebSocket(wsUrl);
```

The server sends `connection.ready` after accepting the ticket. A close code `4401` means the ticket is missing, invalid, expired or already used; request a fresh ticket. `4403` means the browser Origin is not allowed.

### Step 4: Subscribe and wait for acknowledgement

Send a subscription only after `connection.ready`. Use the station's public code, or filter by classification. Both filters can be combined; when both are set, an event must match both. To receive all stations, subscribe with empty filters.

```json
{"action":"subscribe","filters":{"classification":"bilateral_consumer"}}
```

Wait for `subscription.updated` before treating the subscription as active.

### Step 5: Fetch the fleet snapshot and reconcile

After the subscription acknowledgement, call `GET /readings/latest` once. It returns the whole fleet, so do not call one latest endpoint per station. The response's `station_classifications` map associates each reading's `station_id` with its classification.

Merge snapshot readings and WebSocket readings by `(station_id, unit_id)`. Compare `ts` before replacing a stored reading: keep whichever has the newer timestamp. This prevents a snapshot response that finishes late from overwriting an event received while the request was in flight. A null `ts` means the unit has no recorded reading; it does not, by itself, confirm an offline state.

### Step 6: Apply live events

For `telemetry.updated`, read the canonical object from `event.data` and update only that station/unit entry. Classification is in `event.meta.classification`; do not add it to or expect it inside the canonical reading. Preserve `mw: 0` as a real standby reading; only `null` means no measurement. `device.online` and `device.offline` are separate status events, not telemetry readings.

The server supports `{"action":"ping"}` and replies with `{"event":"pong","data":{}}`. Use it as an application-level keepalive if needed. Do not use frequent history requests as a substitute for the live WebSocket stream.

### Step 7: Load history only when needed

Request `GET /readings/history` for the station or chart the user selected, rather than requesting 24 hours of one-minute history for every station during initial load. Pass an explicit-offset `from` and `to`, and a supported `resolution` (`1`, `5`, `15`, `30` or `60`). For each series, array index `i` maps to `from + i * resolution_min`; missing values are null.

### Step 8: Recover after disconnect

On close or network failure, stop using that socket and ticket. Reconnect with bounded backoff, obtain a fresh ticket, wait for `connection.ready`, restore the previous subscription, wait for `subscription.updated`, then fetch `/readings/latest` again and merge by timestamp. Redis Pub/Sub does not replay events missed while disconnected.

Treat `ts` as backend receipt time. If it is current but updates only arrive every few minutes, check the source publication cadence. If the event arrives late with an already-old `ts`, investigate ingestion/persistence latency. Keep a distinction between no data, zero-MW standby, stale telemetry and confirmed offline status.
