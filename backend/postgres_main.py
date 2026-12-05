"""PostgreSQL-only ScentHunter web application."""
from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import text

from app.api.catalog_search import router as catalog_search_router
from app.api.phase0_baseline import router as phase0_baseline_router
from app.db import make_engine

app = FastAPI(title="ScentHunter API", version="6.0-postgresql-only")
app.include_router(catalog_search_router)
app.include_router(phase0_baseline_router)


@app.get("/health")
def health():
    """Report healthy only when the configured catalog database answers."""
    engine = None
    try:
        engine = make_engine()
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return JSONResponse({
            "status": "healthy",
            "database": "connected",
            "architecture": "postgresql-catalog-only",
            "public_search": "/api/catalog/search",
        })
    except Exception:
        # Do not expose connection strings, hostnames, or credentials in health output.
        return JSONResponse(
            {
                "status": "unhealthy",
                "database": "unavailable",
                "architecture": "postgresql-catalog-only",
            },
            status_code=503,
        )
    finally:
        if engine is not None:
            engine.dispose()


@app.get("/", include_in_schema=False)
@app.get("/frontend", include_in_schema=False)
def frontend():
    """Send visitors to the UI that is wired to the PostgreSQL catalog API."""
    return RedirectResponse(url="/catalog-demo", status_code=307)
