"""FastAPI application entrypoint configuring routers and CORS."""

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.endpoints import analysis, data, docs, metrics, settings, upload

app = FastAPI(title="FermPlot API", version="0.1.0")

# CORS for frontend (configurable via env)
raw_origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:3100")
allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(data.router, prefix="/api", tags=["data"])
app.include_router(analysis.router, prefix="/api", tags=["analysis"])
app.include_router(docs.router, prefix="/api/docs", tags=["documentation"])
app.include_router(metrics.router, prefix="/api", tags=["metrics"])
app.include_router(settings.router, prefix="/api", tags=["settings"])

@app.get("/")
def read_root():
    """Return basic service status for the API root."""
    return {"message": "FermPlot API is running"}

@app.get("/health")
def health_check():
    """Return health check status for readiness/liveness probes."""
    return {"status": "healthy"}
