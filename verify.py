"""Exercise the deployed workflow and record evidence from the actual HTTP stream."""
import argparse
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

DEMO = "Find campus jobs with weekend shifts, show me advising slots, and open a Wi-Fi ticket."
QUERIES = [
    DEMO,
    "Find campus jobs that have weekday shifts.",
    "Show me advising appointment times.",
    "Please open a ticket for campus Wi-Fi.",
    "Show me campus jobs and advising slots.",
]


def ask(base, text, drill=""):
    headers = {"Content-Type": "application/json"}
    if token := os.getenv("CAMPUS_ID_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    if drill:
        headers["X-Capstone-Drill"] = drill
    body = json.dumps({"text": text}).encode()
    request = Request(base + "/chat", data=body, headers=headers)
    start = time.monotonic()
    frames = []
    with urlopen(request, timeout=130) as response:
        for line in response:
            if line.startswith(b"data: "):
                frames.append(json.loads(line[6:]))
    assert frames and frames[-1]["event"] == "final", frames
    return {"request_id": frames[-1]["request_id"], "drill": drill, "prompt": text,
            "elapsed_ms": round(1000 * (time.monotonic()-start), 2), "frames": frames}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--out", default="evidence/run.json")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    try:
        ask(args.base, "Show me advising slots. My student ID: 987654321.")
    except HTTPError as exc:
        assert exc.code == 400 and "Remove private identifiers" in exc.read().decode()
    else:
        raise AssertionError("Private input was accepted")

    normal = []
    for index in range(1 if args.smoke else 20):
        test = ask(args.base, QUERIES[index % len(QUERIES)])
        final = test["frames"][-1]
        keys = ({"jobs", "advising", "it"}, {"jobs"}, {"advising"}, {"it"},
                {"jobs", "advising"})[index % len(QUERIES)]
        assert set(final["results"]) == keys and not final["errors"], final
        if "jobs" in keys:
            assert any(f.get("agent") == "jobs" and f.get("state") == "working" for f in test["frames"])
            expected = {"J101", "J102"} if index % 5 == 0 else {"J103"} if index % 5 == 1 else {"J101", "J102", "J103"}
            assert {job["id"] for job in final["results"]["jobs"]["jobs"]} == expected, final
        if "advising" in keys:
            assert len(final["results"]["advising"]["available_slots"]) == 2
        if "it" in keys:
            assert final["results"]["it"]["status"] == "open"
            assert final["results"]["it"]["ticket_id"] == "IT-" + test["request_id"]
        normal.append(test)
        print(f"Request {index+1} passed · {test['request_id']}", flush=True)

    failures = []
    for drill, expected in (
        ("slow", "helper timed out"),
        ("unavailable", "tool unavailable"),
        ("malformed", "invalid A2A message"),
    ):
        test = ask(args.base, "Find campus jobs and show me advising slots.", drill)
        final = test["frames"][-1]
        assert set(final["results"]) == {"advising"} and final["errors"] == {"jobs": expected}, final
        failures.append(test)
        print(f"Drill {drill} passed · {test['request_id']}", flush=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"normal": normal, "failures": failures}, indent=2) + "\n")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
