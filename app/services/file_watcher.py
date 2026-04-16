"""
File Watcher — Monitors the logs_input directory for new log files
using the watchdog library and triggers analysis via AnalyzerService.
"""
import asyncio
import logging
import threading
from pathlib import Path
from typing import Optional

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileCreatedEvent

from app.core.config import settings

logger = logging.getLogger("lokilens.file_watcher")

# Supported log file extensions
SUPPORTED_EXTENSIONS = {".txt", ".log"}

# Debounce time in seconds — wait for file write to complete
DEBOUNCE_SECONDS = 2


class _LogFileHandler(FileSystemEventHandler):
    """
    Watchdog event handler that detects new files in logs_input/
    and schedules them for analysis.
    """

    def __init__(self, callback, loop: asyncio.AbstractEventLoop):
        super().__init__()
        self._callback = callback
        self._loop = loop
        self._pending: set[str] = set()

    def on_created(self, event: FileCreatedEvent):
        if event.is_directory:
            return

        filepath = Path(event.src_path)
        if filepath.suffix.lower() not in SUPPORTED_EXTENSIONS:
            logger.debug(f"Ignoring non-log file: {filepath.name}")
            return

        if str(filepath) in self._pending:
            return

        self._pending.add(str(filepath))
        logger.info(f"📄 New file detected: {filepath.name} (waiting {DEBOUNCE_SECONDS}s for write completion)")

        # Schedule the processing after a debounce delay
        # Use a thread timer since we're in the watchdog thread
        timer = threading.Timer(
            DEBOUNCE_SECONDS,
            self._schedule_processing,
            args=(filepath,),
        )
        timer.daemon = True
        timer.start()

    def _schedule_processing(self, filepath: Path):
        """Schedule the async processing on the main event loop."""
        self._pending.discard(str(filepath))

        if not filepath.exists():
            logger.warning(f"File disappeared before processing: {filepath.name}")
            return

        # Schedule the coroutine on the asyncio event loop from the watchdog thread
        asyncio.run_coroutine_threadsafe(
            self._callback(filepath), self._loop
        )


class LogFileWatcher:
    """
    Watches the logs_input directory for new log files and triggers processing.
    
    Usage:
        watcher = LogFileWatcher(on_new_file_callback)
        watcher.start()
        ...
        watcher.stop()
    """

    def __init__(self, callback):
        """
        Args:
            callback: Async function to call when a new file is detected.
                      Signature: async def callback(filepath: Path) -> None
        """
        self._callback = callback
        self._observer: Optional[Observer] = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self):
        """Start watching the logs_input directory."""
        if self._running:
            logger.warning("File watcher is already running")
            return

        watch_dir = settings.logs_input_path
        watch_dir.mkdir(parents=True, exist_ok=True)

        # Get the current asyncio event loop
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.get_event_loop()

        handler = _LogFileHandler(self._callback, loop)
        self._observer = Observer()
        self._observer.schedule(handler, str(watch_dir), recursive=False)
        self._observer.daemon = True
        self._observer.start()
        self._running = True

        logger.info(f"👁️ File watcher started — monitoring: {watch_dir.resolve()}")

    def stop(self):
        """Stop watching the directory."""
        if self._observer and self._running:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._running = False
            logger.info("⏹️ File watcher stopped")

    def __del__(self):
        self.stop()
