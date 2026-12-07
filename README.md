# Campus Support Agents

INFO 520 capstone. The system searches fictional jobs, finds available advising times, and files fictional Wi-Fi tickets. The cloud mode uses Google's Agent Development Kit (ADK) and Gemini on Gemini Enterprise Agent Platform for agent decisions, with seven Cloud Run services hosting the application. The local mode uses rule-based decisions and SQLite so it can run without a cloud account.

## 1. Run locally

Open a terminal in the `campus-capstone` directory that contains `service.py`. Local mode uses Python 3.10 or later and its standard library. In Windows PowerShell, run:

```powershell
python local.py
```

In macOS, Linux, WSL, or Google Cloud Shell, run:

```bash
bash local.sh
```

Leave it running. Open **http://127.0.0.1:8080** in your browser. In Cloud Shell, use **Web Preview → Preview on port 8080** instead. Press **Send request**. Watch the three specialists report progress. The default request should show two weekend jobs, two advising slots, and an open IT ticket.

Open a second terminal in the same directory to run the quick check. Stop the server with Ctrl+C in the first terminal when done. Use `python3` in place of `python` if that is the command for your installation.

```bash
python verify.py --smoke --out evidence/local/smoke.json
```

## 2. Deploy to GCP from Cloud Shell

1. Open [Google Cloud Console](https://console.cloud.google.com/). Select your class-credit project. Ensure billing is enabled and create a budget alert under **Billing → Budgets & alerts**. The alert is a notification threshold.
2. Click **Activate Cloud Shell** at the top of the console. Clone the repository and enter it:

   ```bash
   cd ~
   git clone https://github.com/hetvi0707/capstone.git campus-capstone
   cd campus-capstone
   ```

3. Copy the **project ID** from the Cloud Console project picker. Replace `your-project-id` below. Leave the region as shown unless your class requires a different one. Check the project and signed-in account before deploying.

   ```bash
   export PROJECT_ID=your-project-id
   export REGION=us-central1
   gcloud auth list --filter=status:ACTIVE
   gcloud projects describe "$PROJECT_ID" --format='value(projectId)'
   bash deploy.sh
   ```

   The script enables APIs, builds an image in Cloud Build, creates or reuses the default Firestore database, and deploys seven authenticated services. It creates separate runtime identities and grants service-level access for each call. The model defaults to `gemini-3.5-flash-lite` with the global Gemini endpoint. Check [model availability](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/model-versions) in your project if the model returns 404. Set `GEMINI_MODEL` and `MODEL_LOCATION` before re-running deployment if your project requires another supported model or location.

   Cloud Build uses a dedicated `campus-build` account. It can read the capstone source bucket, push to the capstone Artifact Registry repository, and write build logs. If a managed class project denies API enablement, service account creation, IAM changes, or builds, ask the project's administrator for the permission shown in the error. See [Google's guide to user-managed Cloud Build accounts](https://docs.cloud.google.com/build/docs/securing-builds/configure-user-specified-service-accounts).

   If the Artifact Registry repository was created but the remote Docker build fails, build and push the same Dockerfile from Cloud Shell. `CAPSTONE_IMAGE` tells the deployment script to use the pushed image.

   ```bash
   export CAPSTONE_IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/campus-capstone/campus:shell-$(date -u +%Y%m%d%H%M%S)"
   gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
   docker build --progress=plain -t "$CAPSTONE_IMAGE" . && docker push "$CAPSTONE_IMAGE" && bash deploy.sh
   ```

4. If your Cloud Console account cannot call the Coordinator, have your project admin grant your exact account **Cloud Run Invoker** on **campus-coordinator**. With service IAM permissions, you can do this for your own classroom account:

   ```bash
   ACTIVE_ACCOUNT="$(gcloud auth list --filter=status:ACTIVE --format='value(account)')"
   gcloud run services add-iam-policy-binding campus-coordinator \
     --project="$PROJECT_ID" --region="$REGION" \
     --member="user:$ACTIVE_ACCOUNT" --role=roles/run.invoker
   ```

5. In Cloud Shell, run the authenticated Cloud Run proxy. Leave the proxy running. Use Cloud Shell **Web Preview → Preview on port 8080**, then press **Send request**. You should see live progress and results from your GCP services. Use the direct terminal method in Step 3 if your course environment blocks Web Preview.

   ```bash
   gcloud run services proxy campus-coordinator \
     --project="$PROJECT_ID" --region="$REGION" --port=8080
   ```

## 3. Collect evidence from GCP

Open a second Cloud Shell terminal. Set `PROJECT_ID` and `REGION` again. Run the following in `~/campus-capstone`. The first check runs the full workflow and three failure drills using your cloud account. The second runs all 20 measured requests and the three drills. You can skip the quick check if you've already rehearsed the workflow.

```bash
cd ~/campus-capstone
export PROJECT_ID=your-project-id
export REGION=us-central1
COORDINATOR_URL="$(gcloud run services describe campus-coordinator \
  --project="$PROJECT_ID" --region="$REGION" --format='value(status.url)')"

CAMPUS_ID_TOKEN="$(gcloud auth print-identity-token)" \
  python3 verify.py --base "$COORDINATOR_URL" --smoke --out evidence/gcp-smoke.json

CAMPUS_ID_TOKEN="$(gcloud auth print-identity-token)" \
  python3 verify.py --base "$COORDINATOR_URL" --out evidence/gcp-run.json
```

For a terminal-only live demo, run a single raw streaming request:

```bash
curl -fsSN "$COORDINATOR_URL/chat" \
  -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H 'Content-Type: application/json' \
  -d '{"text":"Find campus jobs with weekend shifts, show me advising slots, and open a Wi-Fi ticket."}'
```

Export Cloud Logging after the tests. If the analyzer says rows are still missing, wait briefly for Cloud Logging ingestion and repeat the export.

```bash
gcloud logging read \
  'resource.type="cloud_run_revision" AND resource.labels.service_name=~"^campus-" AND (jsonPayload.event="hop" OR jsonPayload.event="wire")' \
  --project="$PROJECT_ID" --freshness=2h --limit=10000 --format=json \
  > evidence/gcp-logs.json

python3 analyze.py evidence/gcp-run.json evidence/gcp-logs.json --out evidence/gcp-summary
```

Use Logs Explorer to find the demo request from the chat’s **Request ID**. Replace `REQUEST_ID` below, then open the trace from a matched log entry. Check that it contains the Coordinator, A2A helper calls, and MCP tool spans. A trace can take a short time to appear.

```text
resource.type="cloud_run_revision"
jsonPayload.request_id="REQUEST_ID"
```

Check the helper’s access without a token. A 401 or 403 is the expected result.

```bash
HELPER_URL="$(gcloud run services describe campus-jobs \
  --project="$PROJECT_ID" --region="$REGION" --format='value(status.url)')"
curl -sS -o /dev/null -w '%{http_code}\n' "$HELPER_URL/.well-known/agent-card.json"
```

Use the exported artifacts `requests.csv`, `hops.csv`, and `message-log.md`. The request counts cover each instrumented app HTTP request plus each nonempty JSON response or SSE data event. Agent Card discovery is also counted. Sizes are serialized application body bytes, including SSE framing. HTTP headers, TLS overhead, and model/Firestore SDK payloads are outside this count. Per-hop latency is elapsed client time through response completion. It includes downstream work in streaming calls and the demo's deliberate jobs pause. Model calls get trace spans. Capture a separate end-to-end elapsed time from `gcp-run.json`. Averages and maxima are computed on the 20 successful requests, with drills reported separately.

## 4. Submit and rehearse

| Submit | Use |
|---|---|
| Shared repository link | Source files and this README. Every team member must contribute code and part of the report. |
| Architecture and JSON-RPC flow diagrams | Copy or render both diagrams in [docs/diagrams.md](docs/diagrams.md). |
| 2–3 page report | Complete [docs/report-draft.md](docs/report-draft.md) with your GCP measurements, access test, and team contributions. Export it as a PDF if Canvas asks for one. |
| One-page message log | Use `evidence/gcp-summary/message-log.md`. Preserve the matching IDs when formatting the four JSON excerpts to fit. |
| Live demo and Q&A | Follow [docs/demo.md](docs/demo.md). Keep the deployment available for the presentation. |

Add the results files to the Canvas submission if attachments are accepted. Share the repository with your team and instructor. Keep the raw log export out of Git. If your team needs to start a repository, create an empty shared course repo, then use these commands from the project folder. Replace the URL with your own repository clone URL.

```bash
git init -b main
git add .
git commit -m "Add campus support capstone"
git remote add origin YOUR_REPOSITORY_CLONE_URL
git push -u origin main
```

## 5. Clean up after grading

Delete everything the deployment created, or delete the whole project (stops all billing; recoverable for 30 days):

```bash
export PROJECT_ID=your-project-id REGION=us-central1
bash teardown.sh
# or
gcloud projects delete "$PROJECT_ID"
```

## Design and scope

- The chat page uses SSE over HTTP. Helpers expose an A2A 0.3 JSON-RPC subset for Agent Cards, `message/send`, and `message/stream`. The class workflow uses streaming. It does not require retained A2A task history or re-subscription.
- The stateless MCP servers implement the 2025-06-18 Streamable HTTP JSON response path, including initialization, readiness notification, listing and calling tools. Each tool validates arguments. Tickets are scoped to fictional Wi-Fi issues and stored by request reference. Repeating the same internal create operation reuses the ticket, while sending a new chat request can create another.
- The Coordinator only sends fixed task commands to helpers. The safety rules block recognizable private-data patterns at the entry point and screen combined output. Use only invented data, as required by the brief.
- Diagnostics and synthetic wire capture are enabled for the class project. Read-only work can be resubmitted after a timeout. The Coordinator reports available answers and the failed branch in the same final response.
- Uses Google ADK on Cloud Run with Gemini from Agent Platform. It uses a Cloud Run runtime for HTTP services. If your instructor specifically requires the managed Agent Runtime deployment product, confirm the rubric before presenting this hosting choice.

## References and AI assistance

- INFO 520 capstone brief and presentation instructions.
- [Google ADK A2A and MCP codelab](https://codelabs.developers.google.com/getting-started-mcp-a2a-adk)
- [A2A 0.3 specification](https://a2a-protocol.org/v0.3.0/specification/)
- [MCP Streamable HTTP specification](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)
- [Cloud Run service-to-service authentication](https://docs.cloud.google.com/run/docs/authenticating/service-to-service)
- [Cloud Run distributed tracing](https://docs.cloud.google.com/run/docs/trace)

