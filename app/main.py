import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.api.chat_routes import router as chat_router
from app.api.analyzer_routes import router as analyzer_router, set_services
from app.models.database import init_db
from app.services.analyzer_service import AnalyzerService
from app.services.file_watcher import LogFileWatcher

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("lokilens")

# Global service instances
analyzer_service = AnalyzerService()
file_watcher: Optional[LogFileWatcher] = None


async def _on_new_file(filepath: Path):
    """Callback triggered by file watcher when a new log file is detected."""
    logger.info(f"📄 Processing new file: {filepath.name}")
    await analyzer_service.process_file(filepath)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup and shutdown logic."""
    global file_watcher

    # === STARTUP ===
    logger.info("🚀 LokiLens starting up...")

    # Ensure directories exist
    settings.logs_input_path.mkdir(parents=True, exist_ok=True)
    settings.logs_processed_path.mkdir(parents=True, exist_ok=True)

    # Initialize SQLite database
    await init_db()
    logger.info("📦 Database initialized")

    # Create and inject services into routes
    file_watcher = LogFileWatcher(callback=_on_new_file)
    set_services(analyzer_service, file_watcher)

    # Auto-start file watcher
    file_watcher.start()

    # Process any existing files in logs_input/
    existing_count = await analyzer_service.process_existing_files()
    if existing_count:
        logger.info(f"📋 Processed {existing_count} existing file(s) on startup")

    logger.info("✅ LokiLens is ready!")

    yield

    # === SHUTDOWN ===
    logger.info("⏹️ LokiLens shutting down...")
    if file_watcher:
        file_watcher.stop()
    logger.info("👋 Goodbye!")


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Privacy-first local AI debugging assistant for microservice logs",
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan,
)

# CORS middleware for future Chainlit integration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(chat_router, prefix=settings.API_V1_STR, tags=["Chat"])
app.include_router(analyzer_router, prefix=settings.API_V1_STR, tags=["Analyzer"])


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": settings.PROJECT_NAME,
        "watcher_active": file_watcher.is_running if file_watcher else False,
    }