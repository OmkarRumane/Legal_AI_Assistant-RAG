from fastapi import FastAPI

from apps.api.api.v1.router import api_router
from apps.api.core.config import settings
from apps.api.core.llm import resume_waiting, stop_waiting
from apps.api.core.logging import setup_logging
from apps.api.services.jobs import get_job_manager

logger = setup_logging(settings.log_level)


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.on_event("startup")
    async def startup_event():
        logger.info("Starting AI Legal Assistant API")
        resume_waiting()

    @app.on_event("shutdown")
    async def shutdown_event():
        logger.info("Shutting down API")
        stop_waiting()
        get_job_manager().shutdown()

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
