"""PostgreSQL-only ScentHunter web application."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import text

from app.api.catalog_search import router as catalog_search_router
from app.api.phase0_baseline import router as phase0_baseline_router
from app.db import make_engine

# The real storefront UI lives in frontend/index.html at the repository root.
# It is a self-contained page wired to the live /api/catalog/search endpoint
# and ships inside the Fly image (COPY . . in the Dockerfile; .dockerignore
# does not exclude frontend/). Serve it as the homepage; /catalog-demo stays
# available as the smaller debug/demo UI.
FRONTEND_INDEX = Path(__file__).resolve().parents[1] / "frontend" / "index.html"

app = FastAPI(title="ScentHunter API", version="6.0-postgresql-only")
app.include_router(catalog_search_router)
app.include_router(phase0_baseline_router)


@app.get("/health")
def health():
    """Lightweight liveness check; deliberately does not depend on the database."""
    return JSONResponse({
        "status": "healthy",
        "architecture": "postgresql-catalog-only",
        "public_search": "/api/catalog/search",
    })


@app.get("/ready")
def readiness():
    """Report ready only when the configured canonical catalog database answers."""
    engine = None
    try:
        engine = make_engine()
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return JSONResponse({
            "status": "ready",
            "database": "connected",
            "architecture": "postgresql-catalog-only",
        })
    except Exception:
        # Do not expose connection strings, hostnames, or credentials in readiness output.
        return JSONResponse(
            {
                "status": "not_ready",
                "database": "unavailable",
                "architecture": "postgresql-catalog-only",
            },
            status_code=503,
        )
    finally:
        if engine is not None:
            engine.dispose()


@app.get("/", include_in_schema=False)
def frontend():
    """Serve the real storefront UI wired to the PostgreSQL catalog API."""
    if FRONTEND_INDEX.is_file():
        return FileResponse(FRONTEND_INDEX, media_type="text/html")
    return RedirectResponse(url="/catalog-demo", status_code=307)


@app.get("/frontend", include_in_schema=False)
def frontend_alias():
    """Keep the old /frontend address working: it is the homepage now."""
    return RedirectResponse(url="/", status_code=307)
