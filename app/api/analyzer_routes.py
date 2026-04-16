from fastapi import APIRouter, HTTPException, Query
from typing import Optional, List

from app.models.schemas import AnalyzerStatus, IssueTicket
from app.models.database import (
    get_all_tickets,
    get_ticket_by_id,
    update_ticket_status,
)

router = APIRouter()

# These will be set by main.py during startup
_analyzer_service = None
_file_watcher = None


def set_services(analyzer_service, file_watcher):
    """Called by main.py to inject service instances."""
    global _analyzer_service, _file_watcher
    _analyzer_service = analyzer_service
    _file_watcher = file_watcher


# ===== Analyzer Control Endpoints =====

@router.post("/analyzer/start", response_model=dict)
async def start_analyzer():
    """Start the file watcher daemon."""
    if _file_watcher is None:
        raise HTTPException(status_code=500, detail="File watcher not initialized")

    if _file_watcher.is_running:
        return {"message": "File watcher is already running"}

    _file_watcher.start()
    return {"message": "File watcher started successfully"}


@router.post("/analyzer/stop", response_model=dict)
async def stop_analyzer():
    """Stop the file watcher daemon."""
    if _file_watcher is None:
        raise HTTPException(status_code=500, detail="File watcher not initialized")

    if not _file_watcher.is_running:
        return {"message": "File watcher is not running"}

    _file_watcher.stop()
    return {"message": "File watcher stopped successfully"}


@router.get("/analyzer/status", response_model=AnalyzerStatus)
async def get_analyzer_status():
    """Get current analyzer status including watcher state and ticket counts."""
    if _analyzer_service is None:
        raise HTTPException(status_code=500, detail="Analyzer service not initialized")

    is_running = _file_watcher.is_running if _file_watcher else False
    return await _analyzer_service.get_status(is_watcher_running=is_running)


@router.post("/analyzer/process-now", response_model=dict)
async def process_now():
    """Trigger immediate processing of all files currently in logs_input/."""
    if _analyzer_service is None:
        raise HTTPException(status_code=500, detail="Analyzer service not initialized")

    tickets = await _analyzer_service.process_existing_files()
    return {
        "message": f"Processing complete. {tickets} ticket(s) created/updated.",
        "tickets_created": tickets,
    }


# ===== Issue Ticket Endpoints =====

@router.get("/issues", response_model=List[IssueTicket])
async def list_issues(
    status: Optional[str] = Query(None, description="Filter by status: open, acknowledged, resolved"),
    service: Optional[str] = Query(None, description="Filter by source service name"),
    limit: int = Query(100, ge=1, le=500, description="Max results to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """List all issue tickets with optional filters."""
    return await get_all_tickets(
        status=status, service=service, limit=limit, offset=offset
    )


@router.get("/issues/{ticket_id}", response_model=IssueTicket)
async def get_issue(ticket_id: str):
    """Get a specific issue ticket by ID."""
    ticket = await get_ticket_by_id(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    return ticket


@router.patch("/issues/{ticket_id}/status", response_model=dict)
async def update_issue_status(ticket_id: str, new_status: str = Query(..., description="New status: open, acknowledged, resolved")):
    """Update the status of an issue ticket."""
    valid_statuses = {"open", "acknowledged", "resolved"}
    if new_status not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status '{new_status}'. Must be one of: {valid_statuses}",
        )

    success = await update_ticket_status(ticket_id, new_status)
    if not success:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")

    return {"message": f"Ticket {ticket_id} status updated to '{new_status}'"}
