"""POST /events: the one address the city calls."""
import hmac
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.config import Connection, settings
from app.runtime import inbox

router = APIRouter()
log = logging.getLogger("events")


def _caller(request: Request) -> Connection | None:
    """Which city is this? Every key is compared, in constant time. No key configured: nobody."""
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip().encode()
    found = None
    for connection in settings.connections:
        if hmac.compare_digest(given, connection.key.encode()):
            found = connection
    return found


@router.post("/events")
@router.post("/events/", include_in_schema=False)
async def receive(request: Request) -> JSONResponse:
    connection = _caller(request)
    if connection is None:
        return JSONResponse({"error": "WRONG_KEY"}, status_code=401)
    try:
        event = await request.json()
        if event["kind"] == "CONNECTION_CHECK":
            return JSONResponse({"ok": True})
        run_uid, replaced = await inbox.accept(connection.name, event)
    except (ValueError, KeyError, TypeError) as error:
        log.warning("event not understood: %s", type(error).__name__)
        return JSONResponse({"error": "INVALID_EVENT"}, status_code=400)
    request.app.state.engine.event_stored(run_uid, replaced)
    return JSONResponse({"ok": True})
