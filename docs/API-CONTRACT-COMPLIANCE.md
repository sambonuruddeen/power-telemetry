# API Contract Compliance Report

Source of truth: `/Users/nuruddeenumarsambo/Downloads/API-Structure-Estimate.md`

## Contract items

| Endpoint / Event | Frontend requirement | Current backend implementation | Compliance |
|---|---|---|---|
| Canonical reading | Object keys exactly `station_id`, `unit_id`, `ts`, `mw`, `kv`, `mvar`, `pf`, `hz`; numeric values or null; `0` preserved; explicit-offset ISO 8601 `ts`; `pf` in `[-1, 1]` | `canonical_reading` at `app/services/readings.py:52` previously added harmonic fields; those fields and `_READING_FIELDS` entries were removed; numeric conversion and `pf` range remain implemented | Compliant |
| `GET /api/v1/stations` | Catalog envelope `server_time`, `stations`; station keys `id`, `name`, `type`, `zone`, `units`; unit keys `id`, `name`, `capacity_mw`, `nominal_kv`; ETag/cacheable | Route at `app/api/routes.py:49` previously added `classification` to each station and `equipment_type` to each unit; those fields were removed; ETag and cache headers remain implemented | Compliant |
| `GET /api/v1/readings/latest` | Envelope `server_time`, `readings`; every catalog unit appears once with canonical reading; `Cache-Control: no-store` | Route at `app/api/routes.py:151` previously added `station_classifications` and canonical readings included extra harmonic keys; both extra fields were removed; no-store remains implemented | Compliant |
| `GET /api/v1/readings/history` | Query `station_id`, `from`, `to`, `resolution`; envelope `station_id`, `from`, `to`, `resolution_min`, `units`; each unit contains `unit_id` and `series` with exactly `mw`, `kv`, `mvar`, `pf`, `hz` arrays | Route at `app/api/routes.py:222` previously added `classification`; `aligned_history_series` at `app/services/readings.py:78` previously added `equipment_type` and harmonic series keys; all extra fields were removed; timezone and resolution validation remain implemented | Compliant |
| WebSocket / MQTT push | No WebSocket or MQTT push shape or behavior is specified by the attached document | Existing WebSocket implementation is not part of the attached contract | Unspecified |

## Unspecified items

The attached document does not specify authentication, HTTP error responses, pagination, CORS, or WebSocket behavior. Existing backend behavior is left unchanged.

## Implementation summary

- `app/services/readings.py`: canonical projection and history series now contain only the five frontend measurement fields.
- `app/api/routes.py`: removed extra `classification`, `equipment_type`, and `station_classifications` fields from documented response structures.
- `tests/test_api_contract_http.py`: added ASGI HTTP-boundary checks for the catalog, fleet latest snapshot, and history route.
- `tests/test_latest_readings_route.py`: added exact key assertions for latest and catalog projections.
- `tests/test_reading_contract.py`: updated canonical and history assertions to the attached contract.
- `tests/test_api_contract_http.py`: added ASGI HTTP-boundary value, type, constraint, header, and exact-shape assertions.
- `tests/test_persistence_worker.py`: added exact canonical push-key assertions.

## Verification

- Targeted contract and ASGI HTTP suite: `27 passed`.
- Live Docker application was not available because the configured Docker socket/daemon was unavailable and port `2000` was not running.
- ASGI boundary requests verified HTTP 200 and exact response-key shapes for:
  - `GET /api/v1/stations`
  - `GET /api/v1/readings/latest`
  - `GET /api/v1/readings/history`
- Full suite: `31 passed, 4 failed`. The four failures are in `tests/test_mqtt_worker.py` and occur because `FakeRedis` lacks `exists`; they are outside the documented API contract and in untouched MQTT worker code.

## Outstanding issues

- No implementation ambiguity or unavailable source data was identified for the attached contract.
- Authentication, error-response, WebSocket, and MQTT-push behavior remain unspecified by the attached document, so existing behavior was preserved.

## Second verification pass

### Explicit contract test matrix

| Contract requirement | Verification | Status |
|---|---|---|
| Canonical keys exactly `station_id`, `unit_id`, `ts`, `mw`, `kv`, `mvar`, `pf`, `hz` | Exact key assertions in canonical, latest, and persistence-push tests | Tested |
| Measurement values are numbers or null; `0` is preserved for MW | Numeric/null assertions and explicit zero-MW test | Tested |
| Timestamp is ISO 8601 with an explicit offset | Offset-regex assertions for server, reading, history, and naive-timestamp conversion test | Tested |
| PF is signed and within `[-1, 1]` | Out-of-range and latest-response PF assertions | Tested |
| Fixed units MW, kV, MVAr, PF, Hz | Exact canonical fields and exact history series fields | Tested |
| Station catalog envelope and station/unit fields | ASGI exact-key and value-type assertions | Tested |
| Unit capacity is per unit and no station total is returned | Exact unit keys assert `capacity_mw` and `nominal_kv` only; no station total key | Tested |
| Station type enum | Unit test for `gas`, `hydro`, `steam`, and `other` | Tested |
| Station ID is lowercase and URL-safe | ASGI regex assertion; `StationCreate` already constrains created IDs | Tested |
| Catalog is cacheable with ETag | ASGI ETag and `Cache-Control` assertions | Tested |
| Latest fleet envelope and no-store header | ASGI exact-key and `Cache-Control: no-store` assertions | Tested |
| Every catalog unit appears, including silent units | ASGI silent-unit test asserts one canonical reading with null fields | Tested |
| History query and resolution values | ASGI success test for `resolution=1`; 422 test for `resolution=2`; route validation covers allowed set | Tested |
| History response and time-aligned arrays | ASGI exact envelope/unit/series keys, offsets, array lengths, numeric/null values | Tested |
| Existing push uses canonical reading | Persistence-worker test asserts exact canonical push keys and values | Tested |

### Live vs. in-process verification

- **In-process verification:** FastAPI ASGI transport with mocked database/Redis boundaries. It verifies HTTP status, JSON structure, field types and values, timestamps, and headers.
- **Live-service verification:** Not performed. Docker/OrbStack was unavailable and port `2000` was not running, so no live container or network response was captured.

These methods are intentionally separated; in-process success does not represent a live-service result.
