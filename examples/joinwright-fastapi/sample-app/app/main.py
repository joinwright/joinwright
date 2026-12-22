"""The Acme API."""

from fastapi import FastAPI

from app.routers import health

app = FastAPI(title="Acme")
app.include_router(health.router)
