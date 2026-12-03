"""Start the seven local services using Python, including on Windows."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / "evidence" / "local"
PORTS = {
    "jobs-tool": 8084,
    "calendar-tool": 8085,
    "ticket-tool": 8086,
    "jobs": 8081,
    "advising": 8082,
    "it": 8083,
    "coordinator": 8080,
}


def stop_services(_signal, _frame):
    raise KeyboardInterrupt


def main():
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    urls = {role: f"http://127.0.0.1:{port}" for role, port in PORTS.items()}
    env = dict(os.environ, MODE="local", ENABLE_FAILURE_DRILLS="1", CAPTURE_MESSAGES="1",
               TICKET_DB=str(EVIDENCE / "tickets.sqlite3"))
    env.update({f"{role.upper().replace('-', '_')}_URL": url for role, url in urls.items()})
    services = {}
    try:
        for role, port in PORTS.items():
            log_path = EVIDENCE / f"{role}.jsonl"
            with log_path.open("ab") as output:
                services[role] = subprocess.Popen(
                    [sys.executable, "-u", "service.py"], cwd=ROOT,
                    env=dict(env, ROLE=role, PORT=str(port), SERVICE_URL=urls[role]),
                    stdout=output, stderr=subprocess.STDOUT,
                )

        deadline = time.monotonic() + 10
        pending = set(services)
        while pending:
            for role in tuple(pending):
                if services[role].poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"{role} did not start. Check {EVIDENCE / (role + '.jsonl')}")
                try:
                    with urlopen(urls[role] + "/health", timeout=0.25):
                        pending.remove(role)
                except OSError:
                    pass
            if pending:
                time.sleep(0.1)

        print(f"Campus support is ready at {urls['coordinator']} (Ctrl+C to stop).", flush=True)
        while True:
            for role, process in services.items():
                if process.poll() is not None:
                    raise RuntimeError(f"{role} stopped. Check {EVIDENCE / (role + '.jsonl')}")
            time.sleep(0.25)
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        for process in services.values():
            if process.poll() is None:
                process.terminate()
        for process in services.values():
            process.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_services)
    raise SystemExit(main())
