"""The Acme API."""

from fastapi import FastAPI

from app.routes import (
    health,  # always on, for the load balancer
)

app = FastAPI(title="Acme")
app.include_router(health.router)
