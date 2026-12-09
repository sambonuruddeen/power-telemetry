from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    app_name: str = "Power Telemetry API"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"
    database_url: str = "postgresql+asyncpg://telemetry:telemetry@localhost:5432/telemetry"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout_seconds: int = 30
    redis_url: str = "redis://localhost:6379/0"
    mqtt_host: str = "localhost"
    mqtt_port: int = 8883
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_ca_cert: str | None = None
    mqtt_client_id: str = "power-telemetry-ingestor"
    mqtt_topics: str = "#"
    mqtt_qos: int = 1
    mqtt_tls: bool = True
    mqtt_keepalive: int = 60
    redis_ingest_stream: str = "telemetry:ingest"
    redis_ingest_group: str = "telemetry-persistence"
    redis_ingest_consumer: str = "persistor-1"
    redis_stream_maxlen: int = 1_000_000
    redis_ingest_backpressure_threshold: int = 950_000
    redis_ingest_max_attempts: int = 10
    redis_ingest_dead_letter_stream: str = "telemetry:ingest:dead-letter"
    redis_ingest_batch_size: int = 250
    online_threshold_seconds: int = 30
    api_keys: str = ""
    cors_origins: str = "http://localhost:3000"
    ws_ticket_ttl_seconds: int = 60
    history_default_limit: int = 1000
    history_max_limit: int = 10000

    @property
    def allowed_origins(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def parsed_api_keys(self) -> dict[str, set[str]]:
        result = {}
        for item in self.api_keys.split(";"):
            if not item.strip() or ":" not in item:
                continue
            key, scopes = item.split(":", 1)
            result[key.strip()] = {s.strip() for s in scopes.split(",") if s.strip()}
        return result

@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings()
