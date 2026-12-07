import asyncio, json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.core.redis import redis
from app.core.config import settings

router = APIRouter()

@router.websocket("/ws")
async def telemetry_socket(websocket: WebSocket):
    origin = websocket.headers.get("origin")
    if origin and origin not in settings.allowed_origins:
        await websocket.close(code=4403, reason="Origin not allowed")
        return
    ticket = websocket.query_params.get("ticket")
    if not ticket or not await redis.getdel(f"ws-ticket:{ticket}"):
        await websocket.close(code=4401, reason="A valid one-time WebSocket ticket is required")
        return
    await websocket.accept()
    pubsub = redis.pubsub()
    await pubsub.subscribe("telemetry:events")
    filters = {"station_id": None, "classification": None}
    await websocket.send_json({"event": "connection.ready", "data": {"message": "Connected", "supported_filters": ["station_id", "classification"]}})
    try:
        while True:
            receive_task = asyncio.create_task(websocket.receive_text())
            event_task = asyncio.create_task(pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0))
            done, pending = await asyncio.wait({receive_task, event_task}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending: task.cancel()
            for task in done:
                result = task.result()
                if task is receive_task:
                    command = json.loads(result)
                    if command.get("action") == "subscribe":
                        f = command.get("filters", {})
                        filters["station_id"] = f.get("station_id")
                        filters["classification"] = f.get("classification")
                        await websocket.send_json({"event": "subscription.updated", "data": filters})
                    elif command.get("action") == "unsubscribe":
                        filters = {"station_id": None, "classification": None}
                        await websocket.send_json({"event": "subscription.updated", "data": filters})
                    elif command.get("action") == "ping": await websocket.send_json({"event": "pong", "data": {}})
                    else: await websocket.send_json({"event": "error", "data": {"message": "Unsupported action"}})
                elif result and result.get("data"):
                    event = json.loads(result["data"])
                    data = event.get("data", {})
                    station = data.get("station") or {}
                    metadata = event.get("meta") or {}
                    if filters["station_id"] and data.get("station_id") != filters["station_id"]: continue
                    classification = metadata.get("classification") or station.get("classification")
                    if filters["classification"] and classification != filters["classification"]: continue
                    await websocket.send_json(event)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        await pubsub.unsubscribe("telemetry:events")
        await pubsub.aclose()
