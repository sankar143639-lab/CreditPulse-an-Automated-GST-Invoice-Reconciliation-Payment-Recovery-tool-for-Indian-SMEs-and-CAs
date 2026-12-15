from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from database import init_db
from api import router as api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await init_db()
    yield
    # Shutdown
    pass


app = FastAPI(
    title="CreditPulse API",
    description="Automated GST & Invoice Reconciliation + Payment Recovery for Indian SMEs",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS for Streamlit frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API routes
app.include_router(api_router, prefix="/api")


@app.get("/")
async def root():
    return {
        "name": "CreditPulse",
        "version": "1.0.0",
        "description": "Automated GST & Invoice Reconciliation + Payment Recovery",
        "docs": "/docs",
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy"}