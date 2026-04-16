"""
SQLite database layer for LokiLens issue tickets.
Uses aiosqlite for async operations.
"""
import aiosqlite
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List, Dict

from app.core.config import settings
from app.models.schemas import IssueTicket

# SQL for creating the issue_tickets table
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS issue_tickets (
    id TEXT PRIMARY KEY,
    title TEXT DEFAULT '',
    severity TEXT NOT NULL,
    source_service TEXT NOT NULL,
    cluster_hash TEXT NOT NULL,
    sample_log TEXT NOT NULL,
    occurrence_count INTEGER DEFAULT 1,
    rca_analysis TEXT DEFAULT '',
    suggested_fix TEXT DEFAULT '',
    error_type TEXT DEFAULT 'unknown',
    status TEXT DEFAULT 'open',
    source_file TEXT DEFAULT '',
    first_seen TEXT,
    last_seen TEXT,
    created_at TEXT NOT NULL
);
"""

CREATE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_cluster_hash ON issue_tickets(cluster_hash);
CREATE INDEX IF NOT EXISTS idx_status ON issue_tickets(status);
CREATE INDEX IF NOT EXISTS idx_source_service ON issue_tickets(source_service);
"""

CREATE_CHATS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS ticket_chats (
    id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

CREATE_CHATS_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_chats_ticket ON ticket_chats(ticket_id);
"""


def _get_db_path() -> str:
    return str(settings.database_file_path)


async def init_db():
    """Create the issue_tickets table if it doesn't exist."""
    async with aiosqlite.connect(_get_db_path()) as db:
        await db.execute(CREATE_TABLE_SQL)
        # Execute index creation statements individually
        for statement in CREATE_INDEX_SQL.strip().split(";"):
            statement = statement.strip()
            if statement:
                await db.execute(statement)

        await db.execute(CREATE_CHATS_TABLE_SQL)
        for statement in CREATE_CHATS_INDEX_SQL.strip().split(";"):
            statement = statement.strip()
            if statement:
                await db.execute(statement)
        await db.commit()


async def save_issue_ticket(ticket: IssueTicket) -> IssueTicket:
    """Insert a new issue ticket into the database."""
    async with aiosqlite.connect(_get_db_path()) as db:
        await db.execute(
            """INSERT INTO issue_tickets 
               (id, title, severity, source_service, cluster_hash, sample_log,
                occurrence_count, rca_analysis, suggested_fix, error_type, 
                status, source_file, first_seen, last_seen, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ticket.id, ticket.title, ticket.severity, ticket.source_service,
                ticket.cluster_hash, ticket.sample_log, ticket.occurrence_count,
                ticket.rca_analysis, ticket.suggested_fix, ticket.error_type,
                ticket.status, ticket.source_file, ticket.first_seen,
                ticket.last_seen, ticket.created_at,
            ),
        )
        await db.commit()
    return ticket


async def get_ticket_by_cluster_hash(cluster_hash: str) -> Optional[IssueTicket]:
    """Find an existing ticket by its cluster hash (for deduplication)."""
    async with aiosqlite.connect(_get_db_path()) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM issue_tickets WHERE cluster_hash = ?", (cluster_hash,)
        )
        row = await cursor.fetchone()
        if row:
            return IssueTicket(**dict(row))
    return None


async def update_ticket_occurrence(
    cluster_hash: str, new_count: int, last_seen: str, source_file: str
):
    """Update occurrence count and last_seen for an existing ticket."""
    async with aiosqlite.connect(_get_db_path()) as db:
        await db.execute(
            """UPDATE issue_tickets 
               SET occurrence_count = occurrence_count + ?, 
                   last_seen = ?,
                   source_file = ?
               WHERE cluster_hash = ?""",
            (new_count, last_seen, source_file, cluster_hash),
        )
        await db.commit()


async def get_all_tickets(
    status: Optional[str] = None,
    service: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[IssueTicket]:
    """Get all issue tickets with optional filters."""
    query = "SELECT * FROM issue_tickets WHERE 1=1"
    params: List = []

    if status:
        query += " AND status = ?"
        params.append(status)
    if service:
        query += " AND source_service = ?"
        params.append(service)

    query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    async with aiosqlite.connect(_get_db_path()) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
        return [IssueTicket(**dict(row)) for row in rows]


async def get_ticket_by_id(ticket_id: str) -> Optional[IssueTicket]:
    """Get a single issue ticket by ID."""
    async with aiosqlite.connect(_get_db_path()) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM issue_tickets WHERE id = ?", (ticket_id,)
        )
        row = await cursor.fetchone()
        if row:
            return IssueTicket(**dict(row))
    return None


async def update_ticket_status(ticket_id: str, new_status: str) -> bool:
    """Update the status of a ticket (open/acknowledged/resolved)."""
    async with aiosqlite.connect(_get_db_path()) as db:
        cursor = await db.execute(
            "UPDATE issue_tickets SET status = ? WHERE id = ?",
            (new_status, ticket_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def get_ticket_count() -> int:
    """Get total number of issue tickets."""
    async with aiosqlite.connect(_get_db_path()) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM issue_tickets")
        row = await cursor.fetchone()
        return row[0] if row else 0


async def save_ticket_chat(ticket_id: str, role: str, content: str) -> None:
    """Save a chat message to persistent memory."""
    now_iso = datetime.now(timezone.utc).isoformat()
    chat_id = str(uuid.uuid4())
    async with aiosqlite.connect(_get_db_path()) as db:
        await db.execute(
            """INSERT INTO ticket_chats (id, ticket_id, role, content, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (chat_id, ticket_id, role, content, now_iso),
        )
        await db.commit()


async def get_ticket_chats(ticket_id: str) -> List[Dict[str, str]]:
    """Retrieve chat history for a specific ticket."""
    async with aiosqlite.connect(_get_db_path()) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT role, content FROM ticket_chats WHERE ticket_id = ? ORDER BY created_at ASC", 
            (ticket_id,)
        )
        rows = await cursor.fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in rows]
