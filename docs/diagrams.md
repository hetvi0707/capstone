# Architecture and message flow

## Architecture

```mermaid
flowchart TD
    B["Student browser"] <-->|"HTTPS and SSE"| C["Cloud Run Coordinator and safety rules"]
    C <-->|"A2A JSON-RPC"| J["Jobs agent"]
    C <-->|"A2A JSON-RPC"| A["Advising agent"]
    C <-->|"A2A JSON-RPC"| I["IT agent"]
    J <-->|"MCP over HTTPS"| JT["Jobs MCP and synthetic catalog"]
    A <-->|"MCP over HTTPS"| AT["Calendar MCP and fake slots"]
    I <-->|"MCP over HTTPS"| IT["Ticket MCP"]
    IT <-->|"Firestore API"| DB["Firestore tickets"]
```

All four agents run on Cloud Run and use ADK with Gemini in cloud mode. Each service has a dedicated service account. Cloud Run IAM gates each inbound call, and each service exports tracing spans and structured logs.

## Jobs request on the wire

```mermaid
sequenceDiagram
    participant B as Student browser
    participant C as Coordinator
    participant J as Jobs agent
    participant T as Jobs MCP
    B->>C: POST /chat with student question
    C->>J: GET /.well-known/agent-card.json
    J-->>C: Agent Card with skills and streaming interface
    C->>J: JSON-RPC message/stream with fixed jobs command
    J-->>C: SSE submitted and working updates
    C-->>B: SSE progress
    J->>T: JSON-RPC initialize
    T-->>J: Protocol version and capabilities
    J->>T: notifications/initialized
    T-->>J: HTTP 202 with empty body
    J->>T: JSON-RPC tools/list
    T-->>J: Tool definitions
    J->>T: JSON-RPC tools/call
    T-->>J: Matching job records
    J-->>C: SSE artifact and completed status
    C-->>B: SSE final combined reply
```

JSON-RPC requests have `jsonrpc`, `id`, `method`, and `params` fields. Responses echo the JSON-RPC request ID and contain a `result` or `error`. A readiness notification has no JSON-RPC ID. The A2A task ID identifies one specialist task, while the app request ID correlates logs across all branches. The W3C trace context carries the distributed trace identity.
