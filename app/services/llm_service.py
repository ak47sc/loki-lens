from langchain_community.llms import Ollama
from langchain_core.prompts import ChatPromptTemplate
from app.core.config import settings
from app.models.schemas import ErrorCluster
import json
import logging
from typing import List, Dict

logger = logging.getLogger("lokilens.llm_service")


class LLMService:
    def __init__(self):
        # Initialize the local offline model
        self.llm = Ollama(
            base_url=settings.OLLAMA_BASE_URL,
            model=settings.DEFAULT_MODEL
        )

    def generate_response(self, user_message: str, system_prompt: str = None) -> str:
        # Define default behavior if no system prompt is provided
        if not system_prompt:
            system_prompt = "You are a helpful, precise, and concise AI assistant."

        # Construct the prompt template
        prompt = ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            ("user", "{input}")
        ])

        # Create the execution chain
        chain = prompt | self.llm
        
        # Invoke the local model
        response = chain.invoke({"input": user_message})
        return response

    def chat_with_memory(self, system_prompt: str, history: List[Dict[str, str]], user_message: str) -> str:
        """
        Conduct a chat with standard dictionary history format.
        History is a list of dicts with 'role' ('user' or 'assistant') and 'content'.
        """
        # Escape literal curly braces because LangChain evaluates these as template variables
        safe_system = system_prompt.replace("{", "{{").replace("}", "}}")
        messages = [("system", safe_system)]
        
        for msg in history:
            role = "ai" if msg["role"] == "assistant" else "user"
            safe_content = msg["content"].replace("{", "{{").replace("}", "}}")
            messages.append((role, safe_content))
            
        messages.append(("user", "{input}"))
        
        prompt = ChatPromptTemplate.from_messages(messages)
        chain = prompt | self.llm
        return chain.invoke({"input": user_message})

    def analyze_error_cluster(self, cluster: ErrorCluster) -> dict:
        """
        Analyze an error cluster and generate an RCA (Root Cause Analysis).
        
        Sends the cluster's representative log entries to the LLM with a 
        structured prompt, requesting JSON output with title, RCA, suggested 
        fix, and error classification.

        Returns:
            dict with keys: title, rca_analysis, suggested_fix, error_type
        """
        # Build a concise representation of the cluster for the prompt
        sample_entries = cluster.entries[:5]  # Send at most 5 sample entries
        log_samples = "\n".join([
            f"  [{e.severity}] [{e.service}] [{e.class_name}] {e.message[:500]}"
            for e in sample_entries
        ])

        system_prompt = """You are an expert Site Reliability Engineer (SRE) and backend developer. 
You analyze application error logs and produce structured Root Cause Analysis (RCA) reports.

You MUST respond with valid JSON only. No markdown, no explanation outside the JSON.

JSON schema:
{{
  "title": "A short, descriptive title for this issue (max 100 chars)",
  "rca_analysis": "A detailed root cause analysis explaining why this error is occurring, what component is failing, and the chain of events leading to the failure",
  "suggested_fix": "Specific, actionable steps to fix this issue. Include code changes, configuration updates, or infrastructure actions as appropriate",
  "error_type": "One of: client_side, server_side, upstream, infrastructure, configuration"
}}"""

        user_message = f"""Analyze the following error cluster and provide an RCA.

**Service:** {cluster.service}
**Error Class:** {cluster.class_name}
**Severity:** {cluster.severity}
**Occurrences:** {cluster.occurrence_count}

**Sample Log Entries ({len(sample_entries)} of {cluster.occurrence_count}):**
{log_samples}

Respond with the JSON RCA report only."""

        try:
            raw_response = self.generate_response(
                user_message=user_message,
                system_prompt=system_prompt
            )

            # Try to parse the LLM response as JSON
            # Sometimes LLMs wrap JSON in markdown code blocks, so strip those
            cleaned = raw_response.strip()
            if cleaned.startswith("```json"):
                cleaned = cleaned[7:]
            if cleaned.startswith("```"):
                cleaned = cleaned[3:]
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()

            result = json.loads(cleaned)
            
            def ensure_string(val, default):
                if not val:
                    return default
                if isinstance(val, str):
                    return val
                if isinstance(val, list):
                    formatted = []
                    for item in val:
                        if isinstance(item, dict):
                            formatted.append(" ".join(str(v) for v in item.values()))
                        else:
                            formatted.append(str(item))
                    return "\n- " + "\n- ".join(formatted)
                return str(val)
            
            # Validate required keys exist and ensure string types for Pydantic
            return {
                "title": ensure_string(result.get("title"), f"{cluster.service}: {cluster.class_name} error")[:100],
                "rca_analysis": ensure_string(result.get("rca_analysis"), "Unable to generate RCA"),
                "suggested_fix": ensure_string(result.get("suggested_fix"), "Manual investigation required"),
                "error_type": ensure_string(result.get("error_type"), "unknown"),
            }

        except json.JSONDecodeError:
            logger.warning(f"LLM returned non-JSON response for cluster {cluster.cluster_hash}, using raw text")
            return {
                "title": f"{cluster.service}: {cluster.class_name} error",
                "rca_analysis": raw_response[:2000] if 'raw_response' in dir() else "Failed to parse LLM response",
                "suggested_fix": "Manual investigation required — LLM response was not structured",
                "error_type": "unknown",
            }
        except Exception as e:
            logger.error(f"LLM analysis failed for cluster {cluster.cluster_hash}: {e}")
            return {
                "title": f"{cluster.service}: {cluster.class_name} error",
                "rca_analysis": f"LLM analysis failed: {str(e)}",
                "suggested_fix": "Ensure Ollama is running and the model is available",
                "error_type": "unknown",
            }