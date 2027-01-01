"""Golden Hour: one process that answers the city, works on the cases and serves the portal."""
import contextlib
import logging

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.api import admin, auth, events, portal
from app.privacy import setup_logging
from app.runtime.engine import Engine
from app.store import db

setup_logging()
log = logging.getLogger("main")


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    await db.open_pool()
    await auth.seed()
    app.state.engine = Engine()
    await app.state.engine.start()
    log.info("ready")
    yield
    await app.state.engine.stop()
    await db.pool.close()


app = FastAPI(title="Golden Hour", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
              redirect_slashes=False)
for part in (events, auth, portal, admin):
    app.include_router(part.router)


@app.get("/health")
async def health() -> JSONResponse:
    try:
        await db.row("SELECT 1 AS ok")
    except Exception:
        return JSONResponse({"status": "no database"}, status_code=503)
    return JSONResponse({"status": "ok"})
