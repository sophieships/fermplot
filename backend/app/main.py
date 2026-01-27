"""FastAPI application entrypoint configuring routers and CORS."""

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.endpoints import analysis, data, docs, ingestion, metrics, runs, settings, upload
from app.core.rate_limit import limiter

app = FastAPI(title="FermPlot API", version="0.1.0")

# Rate limiting
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS for frontend (configurable via env)
raw_origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:3100")
allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]
env = os.getenv("ENV", "production")

if env == "development":
    cors_config = {
        "allow_origins": allowed_origins,
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }
else:
    cors_config = {
        "allow_origins": allowed_origins,
        "allow_credentials": True,
        "allow_methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        "allow_headers": ["Authorization", "Content-Type", "X-API-Key"],
    }

app.add_middleware(CORSMiddleware, **cors_config)

app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(data.router, prefix="/api", tags=["data"])
app.include_router(runs.router, prefix="/api", tags=["runs"])
app.include_router(analysis.router, prefix="/api", tags=["analysis"])
app.include_router(docs.router, prefix="/api/docs", tags=["documentation"])
app.include_router(metrics.router, prefix="/api", tags=["metrics"])
app.include_router(settings.router, prefix="/api", tags=["settings"])
app.include_router(ingestion.router, prefix="/api", tags=["ingestion"])

@app.get("/")
def read_root():
    """Return basic service status for the API root."""
    return {"message": "FermPlot API is running"}

@app.get("/health")
def health_check():
    """Return health check status for readiness/liveness probes."""
    return {"status": "healthy"}
