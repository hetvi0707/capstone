"""Campus support services. Run one role per process or Cloud Run service."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from queue import Queue
import re
import sqlite3
from threading import Lock
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROLE = os.getenv("ROLE", "coordinator")
URL = os.getenv("SERVICE_URL", "http://127.0.0.1:8080")
CLOUD = os.getenv("MODE") == "cloud"
FAULTS = os.getenv("ENABLE_FAILURE_DRILLS") == "1"
MCP = "2025-06-18"
A2A = "0.3.0"
LOG_LOCK = Lock()
JOBS = [
    {"id": "J101", "title": "Library Desk Assistant", "schedule": "weekend", "hours": 10},
    {"id": "J102", "title": "Recreation Center Attendant", "schedule": "weekend", "hours": 8},
    {"id": "J103", "title": "Campus Tour Guide", "schedule": "weekday", "hours": 12},
]
SKILLS = {
    "jobs": ("Find campus jobs", "search_jobs", "jobs-tool"),
    "advising": ("Find advising slots", "list_slots", "calendar-tool"),
    "it": ("File a Wi-Fi support ticket", "create_ticket", "ticket-tool"),
}
TOOLS = {
    "jobs-tool": {"search_jobs": {"schedule": {"type": "string", "enum": ["all", "weekend", "weekday"]}}},
    "calendar-tool": {"list_slots": {}},
    "ticket-tool": {
        "create_ticket": {"reference": {"type": "string", "pattern": "^[a-f0-9]{32}$"}},
        "get_ticket_status": {"reference": {"type": "string", "pattern": "^[a-f0-9]{32}$"}},
    },
}
PRIVATE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b\d{7,}\b|\b\d{3}-\d{2}-\d{4}\b|"
    r"\b(?:student\s*id|password|ssn)\s*[:=#]", re.I
)

if CLOUD:
    from google.auth.transport.requests import Request as AuthRequest
    from google.oauth2 import id_token
    from opentelemetry import trace
    from opentelemetry.propagate import extract, inject
    from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": ROLE}), sampler=ALWAYS_ON)
    provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
    trace.set_tracer_provider(provider)
    tracer = trace.get_tracer("campus-capstone")


@contextmanager
def span(name, headers=None, context=None):
    if CLOUD:
        with tracer.start_as_current_span(name, context=extract({key.lower(): value for key, value in headers.items()}) if headers else context):
            yield
    else:
        yield


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def rpc(method, params, request_id=None, notification=False):
    packet = {"jsonrpc": "2.0", "method": method, "params": params}
    if not notification:
        packet["id"] = request_id or uuid4().hex
    return packet


def result(request_id, value):
    return {"jsonrpc": "2.0", "id": request_id, "result": value}


def error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def log(**fields):
    record = {"service": ROLE, **fields}
    if CLOUD:
        current = trace.get_current_span().get_span_context()
        if current.is_valid:
            record["logging.googleapis.com/trace"] = (
                f"projects/{os.environ['GOOGLE_CLOUD_PROJECT']}/traces/{current.trace_id:032x}"
            )
            record["logging.googleapis.com/spanId"] = f"{current.span_id:016x}"
    with LOG_LOCK:
        print(json.dumps(record), flush=True)


def remote(name, path, request_id, packet=None, on_frame=None, drill="", timeout=10):
    base = os.environ[name.upper().replace("-", "_") + "_URL"]
    headers = {"Accept": "application/json, text/event-stream", "X-Request-ID": request_id}
    operation = packet["method"] if packet else "agent-card"
    hop = f"{ROLE} → {name} {operation}"
    with span(hop):
        if CLOUD:
            inject(headers)
            headers["Authorization"] = "Bearer " + id_token.fetch_id_token(AuthRequest(), base)
        if drill:
            headers["X-Capstone-Drill"] = drill
        if path == "/mcp":
            headers["MCP-Protocol-Version"] = MCP
        body = encode(packet) if packet else None
        if body:
            headers["Content-Type"] = "application/json"
        if os.getenv("CAPTURE_MESSAGES") == "1" and packet:
            log(event="wire", request_id=request_id, hop=hop, direction="send", message=packet)
        start = time.monotonic()
        received = frames = 0
        outcome = "ok"
        try:
            with urlopen(Request(base + path, data=body, headers=headers), timeout=timeout) as resp:
                if on_frame and resp.headers.get_content_type() == "text/event-stream":
                    for line in resp:
                        received += len(line)
                        if line.startswith(b"data: "):
                            frame = json.loads(line[6:])
                            frames += 1
                            if os.getenv("CAPTURE_MESSAGES") == "1":
                                log(event="wire", request_id=request_id, hop=hop,
                                    direction="receive", message=frame)
                            on_frame(frame)
                    return None
                payload = resp.read()
                received = len(payload)
                frames = int(bool(payload))
                value = json.loads(payload) if payload else None
                if os.getenv("CAPTURE_MESSAGES") == "1" and packet and value:
                    log(event="wire", request_id=request_id, hop=hop,
                        direction="receive", message=value)
                if isinstance(value, dict) and "error" in value:
                    outcome = "rpc_error"
                return value
        except HTTPError as exc:
            outcome = f"http_{exc.code}"
            received = len(exc.read())
            frames = int(received > 0)
            raise
        except Exception:
            outcome = "transport_error"
            raise
        finally:
            log(event="hop", request_id=request_id, hop=hop, ms=round(1000 * (time.monotonic()-start), 2),
                request_bytes=len(body or b""), response_bytes=received,
                messages=1+frames, outcome=outcome)


def mcp_call(server, tool, arguments, request_id, drill):
    def post(method, params, notification=False):
        response = remote(server, "/mcp", request_id, rpc(method, params, notification=notification),
                          drill=drill)
        if notification:
            return None
        return response["result"]

    hello = post("initialize", {"protocolVersion": MCP, "capabilities": {},
                                "clientInfo": {"name": ROLE, "version": "1.0"}})
    if hello["protocolVersion"] != MCP:
        raise ValueError("Unsupported MCP version")
    post("notifications/initialized", {}, notification=True)
    if tool not in {entry["name"] for entry in post("tools/list", {})["tools"]}:
        raise ValueError("Tool missing")
    reply = post("tools/call", {"name": tool, "arguments": arguments})
    if reply.get("isError"):
        raise ValueError("Tool failed")
    return json.loads(reply["content"][0]["text"])


def ticket(reference, create):
    ticket_id = "IT-" + reference
    entry = {"ticket_id": ticket_id, "category": "Campus Wi-Fi", "status": "open"}
    if CLOUD:
        from google.cloud import firestore
        from google.api_core.exceptions import AlreadyExists
        doc = firestore.Client().collection("campus_tickets").document(ticket_id)
        if create:
            try:
                doc.create(entry)
            except AlreadyExists:
                pass
        return doc.get().to_dict() or {"status": "not found"}
    with sqlite3.connect(os.getenv("TICKET_DB", "tickets.sqlite3")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY)")
        if create:
            db.execute("INSERT OR IGNORE INTO tickets VALUES (?)", (ticket_id,))
        found = db.execute("SELECT id FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    return entry if found else {"status": "not found"}


def call_tool(name, arguments):
    schemas = TOOLS[ROLE]
    if name not in schemas or not isinstance(arguments, dict) or set(arguments) != set(schemas[name]):
        raise ValueError("Invalid tool or arguments")
    if name == "search_jobs":
        schedule = arguments["schedule"]
        if schedule not in ("all", "weekend", "weekday"):
            raise ValueError("Invalid schedule")
        return {"jobs": [j for j in JOBS if schedule in ("all", j["schedule"])]}
    if name == "list_slots":
        return {"available_slots": ["Monday 10:00 AM", "Thursday 2:00 PM"], "timezone": "America/New_York"}
    reference = arguments["reference"]
    if not isinstance(reference, str) or not re.fullmatch("[a-f0-9]{32}", reference):
        raise ValueError("Invalid ticket reference")
    return ticket(reference, name == "create_ticket")


def route(text):
    lower = text.lower()
    matches = {
        "jobs": r"\b(job|jobs|employment|work.study|positions?)\b",
        "advising": r"\b(advising|advisor|appointment|appointments)\b",
        "it": r"\b(wi.?fi|internet|network|ticket)\b",
    }
    if not CLOUD:
        return [key for key, pattern in matches.items() if re.search(pattern, lower)]
    raw = adk_infer(
        "Classify campus support requests. Output only a JSON array containing applicable labels "
        "from jobs, advising, it. Jobs means campus employment, advising means appointment "
        "availability, and it means campus Wi-Fi support. Return [] for unrelated requests.", text
    )
    labels = json.loads(raw.removeprefix("```json").removesuffix("```").strip())
    if not isinstance(labels, list):
        raise ValueError("Unexpected model output")
    return [key for key in SKILLS if key in labels]


def adk_infer(instruction, text):
    from google.adk.agents import Agent
    from google.adk.runners import InMemoryRunner
    from google.genai.types import Content, Part

    async def run():
        agent = Agent(name=ROLE, model=os.environ["GEMINI_MODEL"], instruction=instruction)
        runner = InMemoryRunner(agent=agent, app_name="campus")
        user = "synthetic_student"
        session = await runner.session_service.create_session(app_name="campus", user_id=user)
        answer = ""
        async for event in runner.run_async(
            user_id=user, session_id=session.id, new_message=Content(role="user", parts=[Part(text=text)])
        ):
            if event.is_final_response() and event.content:
                answer = "".join(
                    part.text or "" for part in (event.content.parts or []) if not part.thought
                ).strip()
        if not answer:
            raise ValueError("No model response")
        return answer

    async def bounded_run():
        return await asyncio.wait_for(run(), timeout=20)

    with span(f"{ROLE} ADK Gemini"):
        return asyncio.run(bounded_run())


def helper_args(command, request_id):
    # Only fixed commands cross the A2A boundary. The specialist model never receives student text.
    if ROLE == "jobs":
        options = {"jobs all": "all", "jobs weekend": "weekend", "jobs weekday": "weekday"}
        if command in options:
            return {"schedule": options[command]}
    if ROLE == "advising" and command == "advising availability":
        return {}
    if ROLE == "it" and command == "file Wi-Fi ticket":
        return {"reference": request_id}
    raise ValueError("Unknown task")


def card():
    description, _, _ = SKILLS[ROLE]
    return {"protocolVersion": A2A, "name": ROLE, "description": description, "version": "1.0",
            "url": URL + "/a2a", "preferredTransport": "JSONRPC", "capabilities": {"streaming": True},
            "defaultInputModes": ["text/plain"], "defaultOutputModes": ["application/json"],
            "skills": [{"id": ROLE, "name": description, "description": description, "tags": [ROLE]}]}


def delegate(name, text, request_id, queue, drill, trace_headers):
    with span(f"delegate {name}", headers=trace_headers):
        try:
            agent_card = remote(name, "/.well-known/agent-card.json", request_id)
            base = os.environ[name.upper() + "_URL"]
            if (agent_card["url"] != base + "/a2a" or agent_card["protocolVersion"] != A2A
                    or not agent_card["capabilities"]["streaming"]
                    or name not in {skill["id"] for skill in agent_card["skills"]}):
                raise ValueError("Unexpected Agent Card")
            command = {"advising": "advising availability", "it": "file Wi-Fi ticket"}.get(name)
            if name == "jobs":
                schedule = next((key for key in ("weekend", "weekday") if key in text.lower()), "all")
                command = f"jobs {schedule}"
            task = rpc("message/stream", {"message": {
                "kind": "message", "role": "user", "messageId": uuid4().hex,
                "parts": [{"kind": "text", "text": command}]}})
            if drill == "malformed" and name == "jobs":
                task["params"] = {}
            artifacts = []
            states = []

            def on_frame(frame):
                if frame.get("id") != task["id"] or "error" in frame:
                    raise ValueError("A2A request rejected")
                event = frame["result"]
                if event["kind"] == "status-update":
                    state = event["status"]["state"]
                    states.append(state)
                    queue.put(("progress", {"agent": name, "state": state, "task_id": event["taskId"]}))
                if event["kind"] == "artifact-update":
                    artifacts.extend(part["data"] for part in event["artifact"]["parts"])

            timeout = 1 if drill == "slow" and name == "jobs" else 30
            response = remote(name, "/a2a", request_id, task, on_frame, drill, timeout)
            if (isinstance(response, dict) and response.get("id") == task["id"]
                    and response.get("error", {}).get("code") == -32602):
                queue.put(("outcome", (name, None, "invalid A2A message")))
                return
            if drill == "unavailable" and name == "jobs" and states[-1:] == ["failed"]:
                queue.put(("outcome", (name, None, "tool unavailable")))
                return
            if states[-1:] != ["completed"] or len(artifacts) != 1:
                raise ValueError("Helper did not complete")
            queue.put(("outcome", (name, artifacts[0], None)))
        except Exception as exc:
            log(event="helper_failure", request_id=request_id, helper=name, error_type=type(exc).__name__)
            reason = "helper timed out" if isinstance(exc, TimeoutError) else "helper unavailable"
            queue.put(("outcome", (name, None, reason)))


class Service(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def write_json(self, data, status=200):
        body = encode(data) if data is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def open_stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def event(self, value):
        self.wfile.write(b"data: " + encode(value) + b"\n\n")
        self.wfile.flush()

    def do_GET(self):
        with span("GET " + self.path, headers=dict(self.headers.items())):
            if self.path == "/health":
                self.write_json({"service": ROLE})
            elif self.path == "/.well-known/agent-card.json" and ROLE in SKILLS:
                self.write_json(card())
            elif self.path == "/" and ROLE == "coordinator":
                body = Path(__file__).with_name("index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.write_json(None, 405 if self.path == "/mcp" else 404)

    def do_POST(self):
        with span("POST " + self.path, headers=dict(self.headers.items())):
            try:
                self.dispatch()
            except (BrokenPipeError, ConnectionResetError):
                log(event="client_disconnected")

    def dispatch(self):
        origin = self.headers.get("Origin")
        if origin and (ROLE != "coordinator" or self.headers.get("Sec-Fetch-Site") != "same-origin"):
            return self.write_json({"error": "Origin denied"}, 403)
        incoming_id = self.headers.get("X-Request-ID", "")
        request_id = incoming_id if ROLE != "coordinator" and re.fullmatch("[a-f0-9]{32}", incoming_id) else uuid4().hex
        drill = self.headers.get("X-Capstone-Drill", "") if FAULTS else ""
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16384:
                raise ValueError("Invalid content length")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Expected object")
        except (ValueError, UnicodeError):
            return self.write_json(error(None, -32700, "Invalid JSON body"), 400)
        if self.path == "/chat" and ROLE == "coordinator":
            return self.chat(data, request_id, drill, size)
        if data.get("jsonrpc") != "2.0" or not isinstance(data.get("method"), str):
            return self.write_json(error(data.get("id"), -32600, "Invalid Request"))
        if self.path == "/a2a" and ROLE in SKILLS:
            return self.a2a(data, request_id, drill)
        if self.path == "/mcp" and ROLE in TOOLS:
            return self.mcp(data, drill)
        self.write_json(None, 404)

    def mcp(self, data, drill):
        rid = data.get("id")
        method = data["method"]
        if drill == "unavailable" and ROLE == "jobs-tool":
            return self.write_json(error(rid, -32603, "Drill: tool unavailable"), 503)
        if method == "initialize":
            return self.write_json(result(rid, {"protocolVersion": MCP, "capabilities": {"tools": {}},
                                              "serverInfo": {"name": ROLE, "version": "1.0"}}))
        if method == "notifications/initialized" and "id" not in data:
            return self.write_json(None, 202)
        if method == "tools/list":
            entries = [{"name": name, "description": name.replace("_", " "),
                        "inputSchema": {"type": "object", "properties": fields,
                                        "required": list(fields), "additionalProperties": False}}
                       for name, fields in TOOLS[ROLE].items()]
            return self.write_json(result(rid, {"tools": entries}))
        if method == "tools/call":
            try:
                params = data["params"]
                value = call_tool(params["name"], params.get("arguments", {}))
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.write_json(error(rid, -32602, "Invalid tool or arguments"))
            except Exception as exc:
                log(event="tool_error", error_type=type(exc).__name__)
                return self.write_json(result(rid, {"isError": True, "content": [
                    {"type": "text", "text": "Tool operation failed"}]}))
            return self.write_json(result(rid, {"content": [
                {"type": "text", "text": encode(value).decode()}]}))
        if method == "ping":
            return self.write_json(result(rid, {}))
        self.write_json(error(rid, -32601, "Method not found"))

    def a2a(self, data, request_id, drill):
        rid = data.get("id")
        method = data["method"]
        if method not in ("message/stream", "message/send"):
            return self.write_json(error(rid, -32601, "Method not found"))
        try:
            message = data["params"]["message"]
            if (message["role"] != "user" or message["kind"] != "message"
                    or not message["messageId"] or message["parts"][0]["kind"] != "text"):
                raise ValueError("Invalid message")
            command = message["parts"][0]["text"]
            arguments = helper_args(command, request_id)
        except (KeyError, TypeError, ValueError, IndexError):
            return self.write_json(error(rid, -32602, "Invalid task parameters"))
        task_id, context_id = uuid4().hex, uuid4().hex
        common = {"taskId": task_id, "contextId": context_id}
        streaming = method == "message/stream"

        def status(state, final):
            self.event(result(rid, {"kind": "status-update", **common, "status": {"state": state}, "final": final}))

        if streaming:
            self.open_stream()
            self.event(result(rid, {"kind": "task", "id": task_id, "contextId": context_id,
                                    "status": {"state": "submitted"}}))
            status("working", False)
        try:
            if drill == "slow" and ROLE == "jobs":
                time.sleep(2)
                raise TimeoutError("Slow helper drill")
            if ROLE == "jobs" and not drill:
                time.sleep(2)  # Visible streaming pause for the classroom demo.
            _, tool, server = SKILLS[ROLE]
            if CLOUD:
                # Specialists use ADK to confirm their bounded tool selection.
                selected = adk_infer(
                    f"Your only allowed tool is {tool}. Return its exact name for supported "
                    "campus tasks, or deny for unrelated tasks. Return plain text.", command
                ).strip("`")
                if selected != tool:
                    raise ValueError("Specialist did not select its allowed tool")
            value = mcp_call(server, tool, arguments, request_id, drill)
        except Exception as exc:
            log(event="task_failure", request_id=request_id, error_type=type(exc).__name__)
            if streaming:
                return status("failed", True)
            return self.write_json(result(rid, {"kind": "task", "id": task_id, "contextId": context_id,
                                               "status": {"state": "failed"}}))
        artifact = {"artifactId": uuid4().hex, "name": tool, "parts": [{"kind": "data", "data": value}]}
        if streaming:
            self.event(result(rid, {"kind": "artifact-update", **common, "artifact": artifact, "lastChunk": True}))
            return status("completed", True)
        self.write_json(result(rid, {"kind": "task", "id": task_id, "contextId": context_id,
                                     "artifacts": [artifact], "status": {"state": "completed"}}))

    def chat(self, data, request_id, drill, request_bytes):
        text = data.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 600:
            return self.write_json({"error": "Enter 1–600 characters."}, 400)
        if PRIVATE.search(text):
            return self.write_json({"error": "Remove private identifiers and try again."}, 400)
        if re.search(r"\b(grades?|medical|health records?|payments?|money|bank|salary)\b", text, re.I):
            return self.write_json({"error": "This service handles jobs, advising availability, and Wi-Fi support."}, 400)
        started = time.monotonic()
        received = 0
        frames = 0
        self.open_stream()

        def emit(kind, payload):
            nonlocal received, frames
            frame = {"event": kind, "request_id": request_id, **payload}
            self.event(frame)
            received += len(b"data: " + encode(frame) + b"\n\n")
            frames += 1

        trace_headers = {}
        if CLOUD:
            inject(trace_headers)
        emit("progress", {"agent": ROLE, "state": "routing"})
        try:
            names = route(text)
        except Exception as exc:
            log(event="routing_failure", request_id=request_id, error_type=type(exc).__name__)
            emit("final", {"results": {}, "errors": {"coordinator": "Routing model unavailable"}})
        else:
            # File a ticket only when the student explicitly asks to do so.
            if not re.search(r"\b(?:open|file|create|submit)\b.{0,35}\bticket\b", text, re.I) or re.search(
                    r"\b(?:do not|don.t|never|without|no)\b.{0,35}\bticket\b", text, re.I):
                names = [name for name in names if name != "it"]
            queue = Queue()
            values, errors = {}, {}
            with ThreadPoolExecutor(max_workers=3) as pool:
                for name in names:
                    pool.submit(delegate, name, text, request_id, queue, drill, trace_headers)
                pending = len(names)
                while pending:
                    kind, payload = queue.get()
                    if kind == "progress":
                        emit(kind, payload)
                        continue
                    pending -= 1
                    name, value, reason = payload
                    if reason:
                        errors[name] = reason
                    else:
                        # Ticket references are synthetic operational IDs, allowed in the reply.
                        scrubbed = re.sub(r"IT-[a-f0-9]{32}", "ticket-reference", encode(value).decode())
                        if PRIVATE.search(scrubbed):
                            errors[name] = "Response blocked by safety check"
                        else:
                            values[name] = value
            emit("final", {"results": values, "errors": errors,
                           "hint": "" if names else "Ask about campus jobs, advising, or explicitly request a Wi-Fi ticket."})
        log(event="hop", request_id=request_id, hop="browser → coordinator /chat",
            ms=round(1000*(time.monotonic()-started), 2), request_bytes=request_bytes,
            response_bytes=received, messages=1+frames, outcome="stream_finished")


if __name__ == "__main__":
    host = "0.0.0.0" if CLOUD else "127.0.0.1"
    port = int(os.getenv("PORT", "8080"))
    ThreadingHTTPServer((host, port), Service).serve_forever()
