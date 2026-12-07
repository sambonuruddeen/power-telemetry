import hashlib
from fastapi import Header, HTTPException, Depends
from app.core.config import settings

def require_scope(scope: str):
    async def dependency(x_api_key: str | None = Header(default=None, alias="X-API-Key")):
        if not x_api_key: raise HTTPException(401, "Missing X-API-Key")
        digest = hashlib.sha256(x_api_key.encode()).hexdigest()
        matched = None
        for key, scopes in settings.parsed_api_keys.items():
            if hashlib.sha256(key.encode()).hexdigest() == digest: matched = scopes; break
        if matched is None: raise HTTPException(401, "Invalid API key")
        if "admin" not in matched and scope not in matched: raise HTTPException(403, "Insufficient API scope")
        return {"scopes": matched}
    return dependency
