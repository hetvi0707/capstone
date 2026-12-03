# Autonomous Multi-Agent Campus Support on GCP

INFO 520 · Hetvi Thakkar and [teammate name] · [Date] · [Repository URL]

## 1. What the system does

Campus Support answers three kinds of campus questions in a single chat. Students can find jobs, look up advising availability, and explicitly ask to file a Wi-Fi ticket. The application uses fictional data. The example demo asks for weekend jobs, advising times, and a Wi-Fi ticket in one message.

In the Google Cloud configuration, the Coordinator uses Google ADK and Gemini to classify the request, checks the requested actions, and dispatches the relevant jobs concurrently. Each specialist is configured as a separate Cloud Run service with a published A2A Agent Card. The Coordinator reads the cards and starts one task per specialist. The helpers use MCP for tool calls. The Jobs and Calendar tool servers return seeded data, and the Ticket tool server writes synthetic records in Firestore. See the [architecture and message-flow diagrams](diagrams.md).

## 2. Communication and security

The Coordinator uses JSON-RPC over HTTPS for A2A requests. A helper opens an SSE stream with task state updates and then sends the result artifact. The Coordinator relays progress to the browser as it arrives. The specialist calls the appropriate MCP server using Streamable HTTP. It negotiates the protocol version, reads the advertised tools, and calls the tool with validated arguments. Separating tools from agents lets the same tool service accept calls from an explicitly authorized agent while keeping data access narrow.

Each agent uses a dedicated Google Cloud service account. A Cloud Run caller presents a Google-signed ID token for the intended destination. The Coordinator can invoke the three helpers and each helper can invoke only its assigned tool server in the app. TLS protects cloud traffic and Firestore access is assigned to the Ticket tool identity. The chat rejects common private-data patterns before classification and checks final output. Helpers receive fixed commands and write operations are limited to explicit support-ticket requests.

The authenticated Coordinator health check returned HTTP 200. A direct request to the Jobs Agent Card without credentials returned HTTP 403. An authenticated chat request returned two weekend job listings, two advising slots, and an open fictional Wi-Fi ticket.

## 3. Results from 20 requests

The cloud tests ran on November 30, 2026, in `capstone-project-516322` in `us-central1`. Both the cloud run and the local Windows baseline repeated five synthetic prompts four times. Local mode uses rule-based routing and SQLite. The measurement scripts recorded elapsed milliseconds per instrumented app HTTP hop and counted JSON and SSE application messages and payload bytes. The counts exclude transport headers, encryption overhead, and traffic internal to the model and database client libraries. The `/chat` timing includes downstream work.

| Metric | Local Windows baseline | Google Cloud |
|---|---:|---|
| Successful test requests | 20 of 20 | 20 of 20 |
| `/chat` average / slowest | 1,274.74 / 2,166.50 ms | 2,989.94 / 8,889.61 ms |
| Coordinator → Jobs A2A stream average / slowest | 2,058.54 / 2,089.11 ms | 3,225.04 / 8,101.36 ms |
| Jobs → Jobs MCP tool call average / slowest | 11.49 / 24.90 ms | 24.78 / 31.94 ms |
| Messages per request | 19–51 | 19–51 |
| Application body bytes per request | 3,476–10,597 | 3,502–10,665 |

The first cloud request was the slowest `/chat` request. Its Cloud Trace contained 69 spans, including four ADK model spans and three outbound MCP tool calls. The Jobs branch included a two-second pause to make streaming visible and about 2.02 seconds of model inference. Its catalog call took at most 31.94 ms across the test run. Because the specialists run concurrently, their individual elapsed times overlap. Attach the full `hops.csv` and `requests.csv` tables. [Cloud Trace for the demo request](https://console.cloud.google.com/traces/list?project=capstone-project-516322&tid=2047219859900e61ba936f9f7c073dc6).

## 4. Failure tests

| Test | Verified locally | Google Cloud |
|---|---|---|
| Slow Jobs helper | The Jobs stream timed out and advising results still arrived. | Passed |
| Jobs tool unavailable | The MCP server returned HTTP 503. The Jobs branch failed and advising results still arrived. | Passed |
| Malformed A2A task | The helper returned JSON-RPC `-32602` for invalid parameters. Advising results still arrived. | Passed |

The generated message log links the Jobs A2A request and MCP tool call for request `58612dc3edcf4518ad18adbe29ae85bc`. The report tables, message log, verification output, access checks, and demo trace are in `campus-capstone-cloud-evidence.zip` in the Cloud Shell project folder.

## 5. Team contributions and references

Planned division of work. Add the completed contributions and commit references before submitting.

- Hetvi Thakkar owns Coordinator behavior, A2A routing, streaming, and cloud deployment. She writes the architecture, communication, and security sections and presents the student workflow.
- [Teammate name] owns verification, measurements, and failure tests. They write the results and failure-testing sections and present the trace and message log.

Use the documentation links and AI assistance disclosure in the README. Add references for any other material used.
