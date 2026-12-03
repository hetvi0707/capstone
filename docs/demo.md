# Demo, code review, and Q&A

## Live GCP demo · 10 minutes

1. **0:00–1:00 · Hetvi** explains the three campus use cases and shows the architecture diagram.
2. **1:00–4:00 · Hetvi** submits “Find campus jobs with weekend shifts, show me advising slots, and open a Wi-Fi ticket.” Point out the streamed helper statuses, then show the jobs, advising times, and ticket reference. Read the request ID below the progress list.
3. **4:00–7:00 · Teammate** finds the request in Logs Explorer, compares the Jobs A2A and MCP messages, and opens the corresponding Cloud Trace. Point out the parallel branches and the nested tool call.
4. **7:00–10:00 · Teammate** shows one failure drill and the advising result that still arrives. Summarize the other two drills and the unauthenticated helper access check. Keep an authenticated Cloud Shell open as a fallback for streaming.

## Code walkthrough

| Open | Explain |
|---|---|
| `service.py` → `chat`, `route`, `delegate` | Classification, safety rules, parallel execution, Agent Card validation and SSE aggregation |
| `service.py` → `card`, `a2a` | Skills, JSON-RPC request, A2A task IDs, task status and artifact |
| `service.py` → `mcp_call`, `mcp`, `call_tool` | Negotiation, discovery, arguments, real catalog lookup and ticket storage |
| `deploy.sh` → `invoke`, `deploy` | Dedicated identities, private services and narrowly scoped access |
| `verify.py` and `analyze.py` | The 20 runs, three failure drills, payload measurements and timings |

## Q&A · 5 minutes

- **Why Cloud Run?** Each agent/tool has a separate HTTP service, identity, and deployment. We can demo real network boundaries using managed HTTPS endpoints.
- **What is the difference between A2A and MCP here?** A2A carries a delegated task, progress, and the result between agents. MCP advertises and invokes tools such as a catalog search.
- **How do you know the jobs came from the tool?** Match the same request ID in the A2A and MCP logs, then compare the MCP result to the A2A artifact and the chat.
- **What happens when a helper fails?** The Coordinator reports that branch’s error and returns the successful branches. The drills separately exercise timeout, HTTP 503, and invalid JSON-RPC task parameters.
- **How does the service authenticate the caller?** Cloud Run validates the signed ID token and checks whether the caller's principal can invoke the specific service.
- **How did you measure the network?** Client-side elapsed time and application payload byte counts from actual HTTP calls, with one correlated trace. Quote your deployment’s results.
