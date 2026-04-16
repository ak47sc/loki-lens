# LokiLens 🔍

**LokiLens** is an automated, privacy-first, local AI agent built to streamline Site Reliability Engineering (SRE) and debugging of microservice logs.

By running entirely locally (leveraging Ollama and LangChain), LokiLens monitors log ingestion streams, parses mixed-format log outputs, clusters anomalous entries into distinct error tickets, and dynamically generates Root Cause Analysis (RCA) along with actionable fixes. It pairs a robust FastAPI backend with an interactive Jira-like Streamlit developer interface to facilitate deep, context-aware AI chats per incident.

---

## High-Level Design (HLD)

LokiLens follows a modular, event-driven pattern designed for complete isolation of data mapping and AI execution processing.

### Architecture Overview
1. **Ingestion Layer:** Constantly monitors local directories (`app/logs_input`) via a Daemon (`watchdog`) or accepts files automatically scraped via headless `Playwright` browsers targeting Grafana.
2. **Processing & Engine:** Consumes logs, executes structural hashing on variables (such as TraceIDs, Timestamps, and IPs) to prevent identical traces from overloading the AI, and groups errors into distinct `ErrorClusters`.
3. **AI Layer (Ollama/Qwen):** Executes zero-shot prompts to categorize the specific error trace block into RCA payloads and suggested fixes. 
4. **Persistence Layer (SQLite):** Writes the derived RCA parameters and historical tracking context to a persistent schema so the UI can query metadata instantly.
5. **Presentation Layer (Streamlit):** Serves the full contextualization inside an app-first UI dashboard mapping user chats back to the LLM.

```mermaid
graph TD
    A[Grafana Logs / External Source] -->|Playwright Scraper| B(logs_input/)
    B -->|Watchdog Trigger| C[Analyzer Service]
    
    subgraph Core Processing
        C --> D[Log Processor]
        D -->|Regex / Parsing| E[Structural Clustering]
        E -->|Deduplicated Error Patterns| F[LLM Service / Ollama]
        F -->|JSON RCA Payload| G[(SQLite Database)]
    end
    
    subgraph Presentation & State
        H[FastAPI Routes] <--> G
        I[Streamlit UI - app.py] <--> H
        I <--> |Session State & Chat Context| H
    end
```

---

## Low-Level Design (LLD)

The internal logic focuses heavily on safe interaction between blocking Python file I/O operations, complex Async FastAPI networking logic, and LLM rate-limitation handling.

### Sequence Flow: Log Ingestion & RCA Generation
```mermaid
sequenceDiagram
    participant OS as FileSystem
    participant Watchdog as LogFileWatcher
    participant API as FastAPI
    participant DB as SQLite
    participant LLM as LLMService

    OS->>Watchdog: File Created Event
    Watchdog->>API: _on_new_file(callback)
    API->>API: Parse Log Lines
    API->>API: Structural Hashing & Deduplication
    
    loop Per Unique Error Cluster
        API->>LLM: analyze_error_cluster(sample_entries)
        LLM-->>API: RCA, Title, Suggested Fix (JSON)
        API->>DB: Execute INSERT (IssueTicket)
    end
    API->>OS: Move file to logs_processed/
```

### Sequence Flow: Context-Aware SRE Chat
The UI interacts with the underlying LLM via a REST architectural pattern, restoring SQL memories contextually.

```mermaid
sequenceDiagram
    actor Developer
    participant Streamlit as UI App
    participant Route as Chat Routes
    participant DB as SQLite context
    participant LLM as LLMService

    Developer->>Streamlit: Selects Issue Ticket (Sidebar)
    Streamlit->>Route: GET /issues/{ticket_id}/chat
    Route->>DB: get_ticket_chats(ticket_id)
    DB-->>Streamlit: List[Dict: role/content]
    
    Developer->>Streamlit: Send Codebase Search Query
    Streamlit->>Route: POST /issues/{ticket_id}/chat
    Route->>DB: save_ticket_chat(role="user")
    Route->>DB: get_ticket_chats(context)
    Route->>LLM: chat_with_memory(system_prompt, history, input)
    LLM-->>Route: Generated AI response
    Route->>DB: save_ticket_chat(role="assistant")
    Route-->>Streamlit: Return AI Response String
```

### Key Models & Classes

- **`LogFileWatcher`**: Async IO daemon wrapped via `watchdog` to hook `.log` / `.txt` writes globally without locking the active threads.
- **`ErrorCluster` & `ParsedLogEntry`**: Pydantic schemas validating specific log attributes (Thread, TraceID, Message Body) into safe structures. 
- **`Grafana Scraper`**: Bypasses heavy API configuration requirements by driving a strictly formatted Chrome browser instance via Playwright. Uses automated `st.expander` rendering targets.
- **`ticket_chats` Table**: Employs SQLite isolation separating Ticket generation artifacts from their attached, ephemeral chat discussions seamlessly.

### Links
- [gitHub](https://github.com/ak47sc/loki-lens)
- [Demo video](https://drive.google.com/file/d/1usjOUNyT8SDxwtUdBWedy1EyA1SrgMgL/view?usp=sharing)