# Frontend Integration Contract

Base URL: `https://<telemetry-host>/api/v1`

REST requests use `X-API-Key`. All timestamps returned by the service are UTC ISO-8601. JSON measurements use normalized field names and numeric values where parsing is possible; unavailable/non-numeric values are `null` or retained as a string where appropriate.

## 1. List stations

`GET /stations?classification=bilateral_genco&search=steel`

```json
[
  {
    "id": "<uuid>",
    "code": "pulkit-alloy-steel-ikorodu",
    "name": "Pulkit Alloy & Steel Ikorodu",
    "classification": "bilateral_genco",
    "technology": "industrial",
    "location": "Ikorodu",
    "installed_capacity_mw": null,
    "active": true
  }
]
```

`classification` is `genco` or `bilateral_genco`. It is registry metadata, not derived from the topic.

## 2. Station latest state

`GET /stations/{station_id}/latest`

```json
{
  "station_id": "<uuid>",
  "equipment": [
    {
      "topic": "ndphc/pulkit/lagos/pd",
      "source_id": "pulkitSteel",
      "equipment_external_id": "psl1",
      "equipment_type": "line",
      "measurement_type": "td",
      "measurements": {
        "active_power_mw": 0.54,
        "current_a": 2.56,
        "voltage_kv": 132.75,
        "reactive_power_mvar": 0.22,
        "power_factor": 0.92,
        "frequency_hz": 50.07
      },
      "source_time": "18:38:30",
      "received_at": "2026-12-07T18:38:30+00:00",
      "quality_flags": []
    }
  ]
}
```

The example is illustrative. The service returns the latest cached reading per equipment identity; station-level direct readings use the `station` identity. A station with no data returns `status: no_data`.

## 3. Historical readings

`GET /stations/{station_id}/history?from=2026-12-07T00:00:00Z&to=2026-12-07T23:59:59Z&limit=1000&offset=0`

Returns `data` and `pagination`. The maximum range is 31 days per request and the maximum page size is configured by `HISTORY_MAX_LIMIT`. Currently `interval=raw` is implemented. Aggregate intervals are reserved but not enabled.

## 4. Communication status

`GET /stations/{station_id}/status`

Returns `online`, `offline` or `unknown`, the last-seen time, seconds since last message and last topic. The initial online threshold is configurable with `ONLINE_THRESHOLD_SECONDS`; tune it to the actual publication cadence per station.

## 5. Summary

`GET /telemetry/summary`

Returns station count and counts by classification. It deliberately does not publish a fleet MW total yet: correct totals require an agreed latest-reading selection rule, equipment inclusion/exclusion and direction/sign conventions.

## 6. WebSocket connection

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
{"action":"subscribe","filters":{"station_id":"<uuid>","classification":"bilateral_genco"}}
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
    "station_id":"<uuid>",
    "station":{"station_code":"pulkit-alloy-steel-ikorodu","station_name":"Pulkit Alloy & Steel Ikorodu","classification":"bilateral_genco","location":"Ikorodu"},
    "equipment_type":"line",
    "equipment_external_id":"psl1",
    "measurement_type":"td",
    "measurements":{"active_power_mw":0.54,"voltage_kv":132.75},
    "received_at":"2026-12-07T18:38:30+00:00"
  }
}
```

The full event also contains `topic`, source identifiers, raw payload and quality flags. Use `received_at` to order events. WebSocket events are live notifications; use REST latest/history for initial state and recovery after disconnect. Redis Pub/Sub is not a historical event log.

## 7. Error handling

REST errors use FastAPI's standard `{"detail":"..."}` response. Relevant status codes include 401 (missing/invalid key), 403 (scope), 404 (unknown station), 409 (duplicate station code/topic), 422 (invalid query/body), 501 (aggregate interval not yet implemented).

## 8. Frontend recommendations

- Fetch station registry and each selected station's latest snapshot on page load.
- Obtain a WebSocket ticket and connect; subscribe only to the currently visible scope.
- Apply `telemetry.updated` events to the local latest-state cache.
- On reconnect, fetch latest snapshots again before resuming live updates; do not assume missed Pub/Sub messages will be replayed.
- Use the raw history endpoint for charts until aggregate endpoints are enabled.
- Treat missing values as unavailable, not zero. Treat negative MW as a valid signed reading unless the business rules say otherwise.
- Display quality flags and stale/offline status instead of silently hiding questionable data.
