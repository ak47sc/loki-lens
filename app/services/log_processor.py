"""
Log Processor — Parsing, chunking, and clustering engine for LokiLens.

Supports two log formats:
  - Format A: JSON payload (e.g., trip-service logs)
  - Format B: Spring Boot plaintext (e.g., finance-reporting logs)

Each line in a log file follows: <nanosecond_ts>\t<ISO_timestamp>\t<payload>
"""
import json
import re
import hashlib
import logging
from pathlib import Path
from collections import defaultdict
from typing import List, Dict, Optional

from app.models.schemas import ParsedLogEntry, ErrorCluster
from app.core.config import settings

logger = logging.getLogger("lokilens.log_processor")

# ===== Header Detection =====
# Lines 1-4 of Grafana log exports are metadata headers
HEADER_PATTERNS = [
    re.compile(r"^Line limit:"),
    re.compile(r"^Total bytes processed:"),
    re.compile(r'^Common labels:'),
]

# ===== PII Sanitization Patterns =====
EMAIL_PATTERN = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
IP_PATTERN = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
TOKEN_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
# Generic long hex strings (often session IDs, hashes)
HEX_ID_PATTERN = re.compile(r"\b[0-9a-fA-F]{16,}\b")

# ===== Spring Boot Log Pattern =====
# Format: 2026-04-16 13:45:00.877 ERROR [finance-reporting,trace,span] 7 --- [thread] class  : message
SPRING_BOOT_PATTERN = re.compile(
    r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d{3})\s+"  # datetime
    r"(\w+)\s+"                                                # level
    r"\[([^,\]]*),?([^,\]]*),?([^\]]*)\]\s+"                  # [service,trace,span]
    r"(\d+)\s+---\s+"                                          # pid ---
    r"\[([^\]]*)\]\s+"                                         # [thread]
    r"(\S+)\s+:\s+"                                            # class :
    r"(.*)"                                                    # message
)


def _is_header_line(line: str) -> bool:
    """Check if a line is a metadata header (first few lines of Grafana exports)."""
    stripped = line.strip()
    if not stripped:
        return True  # empty lines are treated as headers
    for pattern in HEADER_PATTERNS:
        if pattern.match(stripped):
            return True
    return False


def _parse_json_payload(payload: str, timestamp_ns: str, timestamp_iso: str, raw_line: str) -> ParsedLogEntry:
    """Parse a JSON-formatted log payload."""
    try:
        data = json.loads(payload)
        return ParsedLogEntry(
            timestamp_ns=timestamp_ns,
            timestamp_iso=timestamp_iso,
            severity=data.get("severity", "UNKNOWN").upper(),
            service=data.get("service", "unknown"),
            thread=data.get("thread", ""),
            class_name=data.get("class", ""),
            message=data.get("message", ""),
            trace_id=data.get("trace", ""),
            raw_line=raw_line,
        )
    except json.JSONDecodeError:
        logger.warning(f"Failed to parse JSON payload, treating as raw message")
        return ParsedLogEntry(
            timestamp_ns=timestamp_ns,
            timestamp_iso=timestamp_iso,
            severity="UNKNOWN",
            service="unknown",
            message=payload,
            raw_line=raw_line,
        )


def _parse_spring_boot_payload(payload: str, timestamp_ns: str, timestamp_iso: str, raw_line: str) -> ParsedLogEntry:
    """Parse a Spring Boot plaintext log payload."""
    match = SPRING_BOOT_PATTERN.match(payload)
    if match:
        return ParsedLogEntry(
            timestamp_ns=timestamp_ns,
            timestamp_iso=timestamp_iso,
            severity=match.group(2).upper(),
            service=match.group(3).strip(),
            thread=match.group(7).strip(),
            class_name=match.group(8).strip(),
            message=match.group(9).strip(),
            trace_id=match.group(4).strip(),
            raw_line=raw_line,
        )
    else:
        # Fallback: couldn't match Spring Boot pattern, store as raw message
        return ParsedLogEntry(
            timestamp_ns=timestamp_ns,
            timestamp_iso=timestamp_iso,
            severity="UNKNOWN",
            service="unknown",
            message=payload,
            raw_line=raw_line,
        )


def parse_log_file(filepath: Path) -> List[ParsedLogEntry]:
    """
    Parse a log file and return a list of ParsedLogEntry objects.
    
    Handles:
    - Skipping header metadata lines (first few lines of Grafana exports)
    - Auto-detecting JSON vs Spring Boot format per line
    - Graceful handling of malformed lines
    """
    entries: List[ParsedLogEntry] = []
    header_section = True  # We're in the header until we see a data line

    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        for line_num, line in enumerate(f, 1):
            line = line.rstrip("\n\r")

            # Skip header section
            if header_section:
                if _is_header_line(line):
                    continue
                else:
                    header_section = False

            # Skip empty lines in the data section
            if not line.strip():
                continue

            # Split on tab: nanosecond_ts \t ISO_timestamp \t payload
            parts = line.split("\t", 2)
            if len(parts) < 3:
                logger.debug(f"Line {line_num}: Insufficient tab-delimited fields, skipping")
                continue

            timestamp_ns = parts[0].strip()
            timestamp_iso = parts[1].strip()
            payload = parts[2].strip()

            # Auto-detect format: JSON starts with {, otherwise Spring Boot
            if payload.startswith("{"):
                entry = _parse_json_payload(payload, timestamp_ns, timestamp_iso, line)
            else:
                entry = _parse_spring_boot_payload(payload, timestamp_ns, timestamp_iso, line)

            entries.append(entry)

    logger.info(f"Parsed {len(entries)} log entries from {filepath.name}")
    return entries


def sanitize_pii(text: str) -> str:
    """Mask PII-sensitive patterns in log text."""
    text = EMAIL_PATTERN.sub("<EMAIL>", text)
    text = IP_PATTERN.sub("<IP>", text)
    text = UUID_PATTERN.sub("<UUID>", text)
    text = TOKEN_PATTERN.sub(r"\1<TOKEN>", text)
    text = HEX_ID_PATTERN.sub("<HEX_ID>", text)
    return text


def compute_cluster_hash(service: str, class_name: str, message: str) -> str:
    """
    Compute a structural hash for clustering similar log entries.
    
    Normalizes variable parts (IDs, timestamps, numbers) to group
    structurally identical errors together regardless of specific values.
    """
    # Normalize the message: replace variable parts with placeholders
    normalized = message
    normalized = UUID_PATTERN.sub("<ID>", normalized)
    normalized = HEX_ID_PATTERN.sub("<ID>", normalized)
    normalized = IP_PATTERN.sub("<IP>", normalized)
    normalized = EMAIL_PATTERN.sub("<EMAIL>", normalized)
    # Replace numbers (but preserve the structure)
    normalized = re.sub(r"\b\d{4,}\b", "<NUM>", normalized)
    # Replace timestamps in message
    normalized = re.sub(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[.\d]*Z?", "<TS>", normalized)

    # Build the key from service + class + normalized message skeleton
    # Truncate long messages to first 500 chars for hashing
    key = f"{service}|{class_name}|{normalized[:500]}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def cluster_entries(entries: List[ParsedLogEntry]) -> List[ErrorCluster]:
    """
    Group log entries by structural similarity using cluster hashes.
    Returns a list of ErrorCluster objects sorted by occurrence count (desc).
    """
    clusters: Dict[str, dict] = {}

    for entry in entries:
        hash_key = compute_cluster_hash(entry.service, entry.class_name, entry.message)

        if hash_key not in clusters:
            clusters[hash_key] = {
                "cluster_hash": hash_key,
                "severity": entry.severity,
                "service": entry.service,
                "class_name": entry.class_name,
                "sample_message": entry.message,
                "entries": [],
                "trace_ids": set(),
            }

        clusters[hash_key]["entries"].append(entry)

        if entry.trace_id:
            clusters[hash_key]["trace_ids"].add(entry.trace_id)

    # Convert to ErrorCluster objects
    result: List[ErrorCluster] = []
    for data in clusters.values():
        cluster = ErrorCluster(
            cluster_hash=data["cluster_hash"],
            severity=data["severity"],
            service=data["service"],
            class_name=data["class_name"],
            sample_message=data["sample_message"],
            occurrence_count=len(data["entries"]),
            entries=data["entries"],
            variable_fields={"trace_ids": list(data["trace_ids"])[:20]},  # Cap at 20
        )
        result.append(cluster)

    # Sort by occurrence count descending
    result.sort(key=lambda c: c.occurrence_count, reverse=True)
    logger.info(f"Clustered {len(entries)} entries into {len(result)} unique error patterns")
    return result


def chunk_entries(
    entries: List[ParsedLogEntry],
    chunk_size: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> List[List[ParsedLogEntry]]:
    """
    Split entries into chunks suitable for LLM processing.
    
    Rules:
    - Each chunk has at most `chunk_size` entries
    - Each chunk's total character count stays under `max_chars`
    - A single log entry is NEVER split across chunks
    """
    if chunk_size is None:
        chunk_size = settings.CHUNK_SIZE
    if max_chars is None:
        max_chars = settings.MAX_CHUNK_CHARS

    chunks: List[List[ParsedLogEntry]] = []
    current_chunk: List[ParsedLogEntry] = []
    current_chars = 0

    for entry in entries:
        entry_chars = len(entry.raw_line)

        # Check if adding this entry would exceed limits
        would_exceed_size = len(current_chunk) >= chunk_size
        would_exceed_chars = (current_chars + entry_chars) > max_chars and len(current_chunk) > 0

        if would_exceed_size or would_exceed_chars:
            chunks.append(current_chunk)
            current_chunk = []
            current_chars = 0

        current_chunk.append(entry)
        current_chars += entry_chars

    # Don't forget the last chunk
    if current_chunk:
        chunks.append(current_chunk)

    logger.info(f"Split {len(entries)} entries into {len(chunks)} chunks")
    return chunks
