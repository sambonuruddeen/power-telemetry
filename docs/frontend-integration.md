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
  "hz": 50.02
}
```

Measurements use fixed units: MW, kV, MVAr, PF and Hz. PF is signed; values outside [-1, 1] are returned as `null`. Invalid/non-finite values are `null`. The original source payload remains stored for traceability. `ts` uses reception time because some source timestamps are time-only and have no reliable date or timezone.

## 2. Station and unit catalog

`GET /stations`

Returns `{ "server_time": "...", "stations": [...] }`. Each station has `id`, `name`, `classification`, `type`, `zone` and `units`. `classification` is `genco` or `bilateral_consumer`, from registry metadata. The public station `id` is its stable lowercase registry code. `type` is `gas`, `hydro`, `steam` or `other`. The response is ETag-cacheable.

Each unit has `id`, `name`, `capacity_mw` and `nominal_kv`. The current source CSVs do not contain a complete unit inventory, capacity or nominal-voltage values. Unit records are active generator equipment rows; unit metadata is nullable until configured. The registry must be populated with all installed units and their per-unit metadata to list units that have never reported and provide gauge capacities. Do not copy station totals onto each unit.

## 3. Fleet latest snapshot

`GET /readings/latest`

The response includes `station_classifications`, a map from public station ID to `genco` or `bilateral_consumer`, alongside the canonical `readings` array. Use this map to classify a reading by its `station_id`; classification is intentionally not added to the canonical reading object.


## 4. Time-aligned history

`GET /readings/history?station_id=kashimbila&from=2026-12-06T14:06:00%2B01:00&to=2026-12-07T14:05:00%2B01:00&resolution=1`

`resolution` is in minutes and accepts `1`, `5`, `15`, `30` or `60`. Both timestamps must include an explicit offset. The maximum range is 31 days per request. The response includes `classification` (`genco` or `bilateral_consumer`), one same-length series array per metric and unit, plus `station_id`, `from`, `to` and `resolution_min`.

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
    "station_id":"kashimbila",
    "unit_id":"unit1",
    "ts":"2026-12-07T14:05:00+00:00",
    "mw":9.57,
    "kv":6.43,
    "mvar":0.53,
    "pf":0.998,
    "hz":50.02
  },
  "meta": {"classification":"genco"}
}
```

The `data` object is the canonical reading. `meta.classification` supports the classification subscription filter and is not part of the reading. WebSocket events are live notifications; use REST latest/history for initial state and recovery after disconnect. Redis Pub/Sub is not a historical event log.

## 8. Error handling

REST errors use FastAPI's standard `{"detail":"..."}` response. Relevant status codes include 401 (missing/invalid key), 403 (scope), 404 (unknown station), 409 (duplicate station code/topic), and 422 (invalid query/body, unsupported resolution, timezone-less history bounds).

## 9. Frontend recommendations

- Fetch the station catalog and one fleet latest snapshot on page load.
- Obtain a WebSocket ticket and connect; subscribe only to the currently visible scope.
- Apply the canonical `telemetry.updated.data` reading to the local latest-state cache.
- On reconnect, fetch latest snapshots again before resuming live updates; do not assume missed Pub/Sub messages will be replayed.
- Use `/readings/history` for charts and infer point times from `from` and `resolution_min`.
- Treat `null` as unavailable and `mw: 0` as reporting standby. Preserve negative MW and signed PF.
- Distinguish an empty latest slot (`ts: null`) from a recent zero-MW reading.
