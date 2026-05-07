"""FastAPI application entry point."""

from fastapi import FastAPI

from backend.routes import api

app = FastAPI(title="Riverline Collections API")

app.include_router(api.router, prefix="/api/v1")
