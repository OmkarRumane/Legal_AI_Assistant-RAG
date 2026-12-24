import threading

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from apps.api.api.v1.router import api_router
from apps.api.core.config import settings
from apps.api.core.llm import resume_waiting, stop_waiting
from apps.api.core.logging import setup_logging
from apps.api.db.metadata_store import purge_documents
from apps.api.services.jobs import TooManyJobsError, get_job_manager

logger = setup_logging(settings.log_level)


PURGE_INTERVAL_SECONDS = 900


def _purge_until(stop: threading.Event) -> None:
    while True:
        try:
            purge_documents(settings.retention_hours)
        except Exception:
            logger.exception("Could not delete expired documents")
        if stop.wait(PURGE_INTERVAL_SECONDS):
            return


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        docs_url=None if settings.public_mode else "/docs",
        redoc_url=None if settings.public_mode else "/redoc",
        openapi_url=None if settings.public_mode else "/openapi.json",
    )

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    stop_purging = threading.Event()

    @app.exception_handler(TooManyJobsError)
    async def too_many_jobs(request, exc):
        return JSONResponse(status_code=429, content={"detail": str(exc)})

    @app.on_event("startup")
    async def startup_event():
        logger.info("Starting AI Legal Assistant API")
        resume_waiting()
        if settings.public_mode:
            stop_purging.clear()
            threading.Thread(target=_purge_until, args=(stop_purging,), daemon=True).start()

    @app.on_event("shutdown")
    async def shutdown_event():
        logger.info("Shutting down API")
        stop_waiting()
        stop_purging.set()
        get_job_manager().shutdown()

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
