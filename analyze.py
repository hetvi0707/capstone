"""Create the per-request counts, per-hop latency, and wire examples for the report."""
import argparse
from collections import Counter
from collections import defaultdict
import csv
import json
from pathlib import Path
from statistics import mean


def load_logs(path):
    raw = path.read_text(encoding="utf-8")
    if raw.lstrip().startswith("["):
        return [row["jsonPayload"] for row in json.loads(raw) if "jsonPayload" in row]
    records = []
    for line in raw.splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def write_csv(path, headers, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("logs", type=Path)
    parser.add_argument("--out", type=Path, default=Path("evidence/summary"))
    args = parser.parse_args()
    run = json.loads(args.run.read_text(encoding="utf-8"))
    first = run["normal"][0]["request_id"]
    by_request = {row["request_id"]: [] for row in run["normal"]}
    by_hop = defaultdict(list)
    samples = {}
    for row in load_logs(args.logs):
        ref = row.get("request_id")
        hop = row.get("hop", "")
        if row.get("event") == "hop" and ref in by_request:
            by_request[ref].append(row)
            by_hop[hop].append(row["ms"])
        if row.get("event") == "wire" and ref == first:
            if hop == "coordinator → jobs message/stream":
                if row["direction"] == "send" or row["message"].get("result", {}).get("kind") == "artifact-update":
                    samples["A2A " + row["direction"]] = row["message"]
            if hop == "jobs → jobs-tool tools/call":
                samples["MCP " + row["direction"]] = row["message"]
    missing = []
    tool_mapping = {"jobs": "jobs-tool", "advising": "calendar-tool", "it": "ticket-tool"}
    for request in run["normal"]:
        ref = request["request_id"]
        expected = {"browser → coordinator /chat"}
        for name in request["frames"][-1]["results"]:
            expected.update(f"coordinator → {name} {method}" for method in ("agent-card", "message/stream"))
            expected.update(
                f"{name} → {tool_mapping[name]} {method}"
                for method in ("initialize", "notifications/initialized", "tools/list", "tools/call")
            )
        if Counter(row["hop"] for row in by_request[ref]) != Counter(expected):
            missing.append(ref)
    if missing or len(samples) != 4:
        parser.error(f"Logs still incomplete: {len(missing)} requests with incomplete or duplicate hop records and {len(samples)}/4 samples found")

    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "requests.csv", ["request_id", "messages", "request_bytes", "response_bytes"],
              [(ref, *(sum(row[k] for row in rows) for k in ("messages", "request_bytes", "response_bytes")))
               for ref, rows in by_request.items()])
    write_csv(args.out / "hops.csv", ["hop", "samples", "average_ms", "slowest_ms"],
              [(hop, len(times), round(mean(times), 2), max(times)) for hop, times in sorted(by_hop.items())])
    blocks = []
    for label in ("A2A send", "A2A receive", "MCP send", "MCP receive"):
        blocks.append(f"**{label}**\n\n```json\n{json.dumps(samples[label], ensure_ascii=False)}\n```")
    (args.out / "message-log.md").write_text(
        f"# A2A and MCP message log\n\nDemo request ID `{first}`\n\n"
        "These bodies show Coordinator → Jobs and Jobs → Jobs MCP for one request. "
        "The A2A response is one SSE artifact event. The MCP result contains the matching catalog entries. "
        "Transport headers are omitted. All identifiers and listings are synthetic.\n\n"
        + "\n\n".join(blocks) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
