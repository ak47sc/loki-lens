"""
Analyzer Service — The orchestrator that ties parsing, clustering, LLM analysis,
and database storage together into a complete log analysis pipeline.
"""
import uuid
import shutil
import logging
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from app.core.config import settings
from app.services.log_processor import parse_log_file, cluster_entries, chunk_entries, sanitize_pii
from app.services.llm_service import LLMService
from app.models.database import (
    save_issue_ticket,
    get_ticket_by_cluster_hash,
    update_ticket_occurrence,
    get_ticket_count,
)
from app.models.schemas import IssueTicket, ErrorCluster, AnalyzerStatus

logger = logging.getLogger("lokilens.analyzer")


class AnalyzerService:
    """Orchestrates the full log analysis pipeline for a single file."""

    def __init__(self):
        self.llm_service = LLMService()
        self.last_processed_file: Optional[str] = None
        self.last_processed_at: Optional[str] = None
        self._processing = False

    @property
    def is_processing(self) -> bool:
        return self._processing

    async def process_file(self, filepath: Path) -> int:
        """
        Main pipeline: parse → cluster → analyze → store → move.
        
        Returns the number of new/updated issue tickets created.
        """
        if self._processing:
            logger.warning(f"Already processing a file, skipping {filepath.name}")
            return 0

        self._processing = True
        tickets_created = 0

        try:
            logger.info(f"▶ Starting analysis of: {filepath.name}")

            # Step 1: Parse the log file
            entries = parse_log_file(filepath)
            if not entries:
                logger.warning(f"No log entries found in {filepath.name}")
                await self._move_to_processed(filepath)
                return 0

            logger.info(f"  Parsed {len(entries)} entries")

            # Step 2: Cluster similar entries
            clusters = cluster_entries(entries)
            logger.info(f"  Found {len(clusters)} unique error patterns")

            # Step 3: For each cluster, run LLM analysis and store
            for cluster in clusters:
                try:
                    tickets_created += await self._process_cluster(
                        cluster, filepath.name
                    )
                except Exception as e:
                    logger.error(f"  Failed to process cluster {cluster.cluster_hash}: {e}")
                    continue

            # Step 4: Move file to processed directory
            await self._move_to_processed(filepath)

            self.last_processed_file = filepath.name
            self.last_processed_at = datetime.now(timezone.utc).isoformat()

            logger.info(
                f"✓ Completed analysis of {filepath.name}: "
                f"{tickets_created} tickets created/updated from {len(clusters)} clusters"
            )

        except Exception as e:
            logger.error(f"✗ Failed to process {filepath.name}: {e}", exc_info=True)
        finally:
            self._processing = False

        return tickets_created

    async def _process_cluster(self, cluster: ErrorCluster, source_file: str) -> int:
        """
        Process a single error cluster:
        - Check for existing ticket (deduplication by cluster_hash)
        - If exists: update occurrence count
        - If new: run LLM analysis and create ticket
        """
        # Check for existing ticket with same cluster_hash
        existing = await get_ticket_by_cluster_hash(cluster.cluster_hash)

        now_iso = datetime.now(timezone.utc).isoformat()

        if existing:
            # Update existing ticket's occurrence count
            await update_ticket_occurrence(
                cluster_hash=cluster.cluster_hash,
                new_count=cluster.occurrence_count,
                last_seen=now_iso,
                source_file=source_file,
            )
            logger.info(
                f"  ↻ Updated existing ticket for [{cluster.service}] "
                f"{cluster.class_name} (+{cluster.occurrence_count} occurrences)"
            )
            return 0  # Not a new ticket

        # New cluster — run LLM analysis
        logger.info(
            f"  ⚡ Analyzing new cluster: [{cluster.service}] {cluster.class_name} "
            f"({cluster.occurrence_count} occurrences)"
        )

        # If cluster has too many entries, chunk them for better LLM context
        rca_result = self._analyze_cluster_with_chunking(cluster)

        # Create and save the issue ticket
        ticket = IssueTicket(
            id=str(uuid.uuid4()),
            title=rca_result["title"],
            severity=cluster.severity,
            source_service=cluster.service,
            cluster_hash=cluster.cluster_hash,
            sample_log=sanitize_pii(cluster.sample_message[:2000]),
            occurrence_count=cluster.occurrence_count,
            rca_analysis=rca_result["rca_analysis"],
            suggested_fix=rca_result["suggested_fix"],
            error_type=rca_result["error_type"],
            status="open",
            source_file=source_file,
            first_seen=now_iso,
            last_seen=now_iso,
            created_at=now_iso,
        )

        await save_issue_ticket(ticket)
        logger.info(f"  ✓ Created ticket: {ticket.title}")
        return 1

    def _analyze_cluster_with_chunking(self, cluster: ErrorCluster) -> dict:
        """
        If the cluster's entries are too large for a single LLM call,
        chunk them and analyze the first chunk (representative sample).
        """
        # For very large clusters, we only need a representative sample
        # The LLM only needs the first few entries to understand the pattern
        if len(cluster.entries) > settings.CHUNK_SIZE:
            # Create a trimmed cluster with limited entries for LLM
            trimmed_cluster = ErrorCluster(
                cluster_hash=cluster.cluster_hash,
                severity=cluster.severity,
                service=cluster.service,
                class_name=cluster.class_name,
                sample_message=cluster.sample_message,
                occurrence_count=cluster.occurrence_count,  # Keep real count
                entries=cluster.entries[: settings.CHUNK_SIZE],
                variable_fields=cluster.variable_fields,
            )
            return self.llm_service.analyze_error_cluster(trimmed_cluster)
        else:
            return self.llm_service.analyze_error_cluster(cluster)

    async def _move_to_processed(self, filepath: Path):
        """Move a processed file to the logs_processed directory."""
        dest_dir = settings.logs_processed_path
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Add timestamp prefix to avoid filename collisions
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = dest_dir / f"{timestamp}_{filepath.name}"

        try:
            shutil.move(str(filepath), str(dest))
            logger.info(f"  📦 Moved to: {dest}")
        except Exception as e:
            logger.error(f"  Failed to move {filepath.name} to processed: {e}")

    async def process_existing_files(self) -> int:
        """Scan logs_input/ for any existing files and process them."""
        input_dir = settings.logs_input_path
        if not input_dir.exists():
            return 0

        files = sorted(input_dir.glob("*"))
        log_files = [f for f in files if f.is_file() and f.suffix in (".txt", ".log")]

        if not log_files:
            logger.info("No existing files to process in logs_input/")
            return 0

        logger.info(f"Found {len(log_files)} existing file(s) to process")
        total_tickets = 0
        for f in log_files:
            total_tickets += await self.process_file(f)

        return total_tickets

    async def get_status(self, is_watcher_running: bool = False) -> AnalyzerStatus:
        """Get current analyzer status."""
        input_dir = settings.logs_input_path
        files_in_queue = 0
        if input_dir.exists():
            files_in_queue = len([
                f for f in input_dir.iterdir()
                if f.is_file() and f.suffix in (".txt", ".log")
            ])

        total = await get_ticket_count()

        return AnalyzerStatus(
            is_running=is_watcher_running,
            last_processed_file=self.last_processed_file,
            last_processed_at=self.last_processed_at,
            total_tickets=total,
            files_in_queue=files_in_queue,
        )
