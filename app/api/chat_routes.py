from fastapi import APIRouter, HTTPException
from typing import List, Dict, Any
from pydantic import BaseModel
from app.models.schemas import ChatRequest, ChatResponse
from app.services.llm_service import LLMService
from app.core.config import settings
from app.models.database import get_ticket_chats, save_ticket_chat, get_ticket_by_id

router = APIRouter()
llm_service = LLMService()

class TicketChatRequest(BaseModel):
    message: str

@router.post("/generate", response_model=ChatResponse)
async def chat_endpoint(request: ChatRequest):
    try:
        reply = llm_service.generate_response(
            user_message=request.message,
            system_prompt=request.system_prompt
        )
        return ChatResponse(
            reply=reply,
            model_used=settings.DEFAULT_MODEL
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/issues/{ticket_id}/chat")
async def get_chat_history(ticket_id: str) -> List[Dict[str, Any]]:
    """Get the chat history for a specific issue ticket."""
    return await get_ticket_chats(ticket_id)

@router.post("/issues/{ticket_id}/chat")
async def post_chat_message(ticket_id: str, request: TicketChatRequest):
    """Post a new message to the ticket's chat and get the AI response."""
    ticket = await get_ticket_by_id(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
        
    history = await get_ticket_chats(ticket_id)
    
    system_prompt = f"You are analyzing a specific issue ticket.\nTitle: {ticket.title}\nService: {ticket.source_service}\nLog Sample: {ticket.sample_log}\nInitial RCA: {ticket.rca_analysis}"
    
    # Save the user's message to persistent DB
    await save_ticket_chat(ticket_id, "user", request.message)
    
    # Send all history including new message to the local LLM
    try:
        reply = llm_service.chat_with_memory(
            system_prompt=system_prompt,
            history=history,
            user_message=request.message
        )
        
        # Save the assistant's reply
        await save_ticket_chat(ticket_id, "assistant", reply)
        return {"reply": reply}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))