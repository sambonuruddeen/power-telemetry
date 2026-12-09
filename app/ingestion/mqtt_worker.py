import hashlib, json, ssl, logging
import paho.mqtt.client as mqtt
from redis import Redis
from app.core.config import settings
from app.ingestion.normalizer import normalize_message

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("mqtt-ingestor")
r = Redis.from_url(settings.redis_url, decode_responses=True)


def delivery_key(topic: str, packet_id: int, payload: bytes, record_index: int) -> str:
    payload_digest = hashlib.sha256(payload).hexdigest()
    return hashlib.sha256(
        f"{topic}|{packet_id}|{payload_digest}|{record_index}".encode()
    ).hexdigest()

def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        topics = [x.strip() for x in settings.mqtt_topics.split(",") if x.strip()]
        for topic in topics: client.subscribe(topic, qos=settings.mqtt_qos)
        log.info("Connected; subscribed to %s", topics)
    else: log.error("MQTT connection failed: %s", reason_code)

def on_message(client, userdata, msg):
    try:
        raw = msg.payload.decode("utf-8", errors="replace")
        try: payload = json.loads(raw)
        except json.JSONDecodeError: payload = raw
        records = normalize_message(msg.topic, payload)
        stream_length = r.xlen(settings.redis_ingest_stream)
        if stream_length + len(records) >= settings.redis_ingest_backpressure_threshold:
            raise RuntimeError(
                f"Redis ingestion stream would exceed backpressure threshold: "
                f"{stream_length} + {len(records)}"
            )
        for index, record in enumerate(records):
            # The packet id is stable across MQTT redelivery while the payload
            # digest prevents reuse of a packet id for a different message from
            # colliding with the prior delivery. This is internal stream data;
            # it is not added to the API or telemetry event payloads.
            dedupe_key = delivery_key(msg.topic, msg.mid, msg.payload, index)
            r.xadd(
                settings.redis_ingest_stream,
                {
                    "record": json.dumps(record, separators=(",", ":")),
                    "dedupe_key": dedupe_key,
                },
                maxlen=settings.redis_stream_maxlen,
                approximate=False,
            )
        if msg.qos > 0: client.ack(msg.mid, msg.qos)
    except Exception:
        log.exception("Failed to enqueue MQTT message from %s", msg.topic)

def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=settings.mqtt_client_id, protocol=mqtt.MQTTv311, manual_ack=True)
    if settings.mqtt_username: client.username_pw_set(settings.mqtt_username, settings.mqtt_password)
    if settings.mqtt_tls:
        if settings.mqtt_ca_cert: client.tls_set(ca_certs=settings.mqtt_ca_cert, cert_reqs=ssl.CERT_REQUIRED)
        else: client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
    client.on_connect, client.on_message = on_connect, on_message
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.connect(settings.mqtt_host, settings.mqtt_port, settings.mqtt_keepalive)
    client.loop_forever()

if __name__ == "__main__": main()
