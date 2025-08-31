from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.endpoints import upload, data, analysis

app = FastAPI(title="FermPlot API", version="0.1.0")

# CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(upload.router, prefix="/api", tags=["upload"])
app.include_router(data.router, prefix="/api", tags=["data"])
app.include_router(analysis.router, prefix="/api", tags=["analysis"])

@app.get("/")
def read_root():
    return {"message": "FermPlot API is running"}

@app.get("/health")
def health_check():
    return {"status": "healthy"}