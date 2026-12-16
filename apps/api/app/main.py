from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.startup import check_production_settings

# The interactive API pages describe every route; only for development.
PUBLIC_DOCS_ENVIRONMENTS = ("development", "test")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    check_production_settings(settings)
    yield


def create_app() -> FastAPI:
    docs = settings.environment in PUBLIC_DOCS_ENVIRONMENTS
    app = FastAPI(
        lifespan=lifespan,
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Voteneering Situation Room: a private election situation room. "
            "All figures are agent-reported, not official."
        ),
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.include_router(api_router, prefix="/api/v1")
    return app


app = create_app()
