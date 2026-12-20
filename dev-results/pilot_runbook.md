# Vertex pilot runbook (D1-C)

One-time setup, then a 3-task × 3-model pilot. Everything runs on the Mac.
Keys live in `~/.ple-local.env`, outside the repo. Cost guard: set a GCP
budget alert ($20–30) in Cloud Console → Billing → Budgets **before** step 1.

## 0. Prerequisites

- GCP project with **Vertex AI API enabled**, billing on, budget alert set.
- [`gcloud` CLI](https://cloud.google.com/sdk/docs/install) installed.
- Hugging Face account with access granted to the gated dataset
  `google/physical-engineerings-last-exam`.

## 1. Authenticate and write `~/.ple-local.env`

```bash
gcloud auth application-default login   # browser opens; pick the pilot project

KEY=$(openssl rand -hex 24)
cat > ~/.ple-local.env <<EOF
VERTEXAI_PROJECT=<your-gcp-project-id>
MODEL_PROXY_KEY=$KEY
MODEL_PROXY_URL=http://host.docker.internal:4000
HF_TOKEN=<your-huggingface-token>
EOF
chmod 600 ~/.ple-local.env
unset KEY
```

`MODEL_PROXY_URL` uses `host.docker.internal`, not `localhost`: the task
containers reach the proxy through Docker Desktop's host alias. The repo's
`.gitignore` already keeps `*.env` out of git; the file is outside the repo
anyway.

## 2. Start the model proxy (per session)

```bash
cd ~/ple
set -a; source ~/.ple-local.env; set +a
kit/model_proxy/start.sh > /tmp/model_proxy.log 2>&1 &
sleep 45   # first start downloads LiteLLM
tail -5 /tmp/model_proxy.log
```

Listens on `:4000`. Stop it later with `kill %1` (or `pkill -f litellm`).

## 3. Smoke test: one request per candidate and the judge

Each prints a short chat reply. A `401`/`403` means `MODEL_PROXY_KEY` is
wrong; a Vertex error means the project or model access needs fixing.

```bash
source ~/.ple-local.env
for M in gemini-3.8-flash gemini-4-argon claude-opus-5-5 claude-opus-5-5-judge; do
  echo "=== $M ==="
  curl -s --max-time 120 http://localhost:4000/v1/chat/completions \
    -H "Authorization: Bearer $MODEL_PROXY_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"$M\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the single word OK.\"}],\"max_completion_tokens\":2000}" \
    | python3 -c 'import json,sys; r=json.load(sys.stdin); print(r["choices"][0]["message"]["content"][:80] if "choices" in r else r)'
done
```

`max_completion_tokens` is set because Claude models reject requests without a
token cap. The judge name `claude-opus-5-5-judge` runs at the model's standard
effort — exactly what the leaderboard's judge uses.

## 4. Fill the two pilot task slots

```bash
cd ~/ple-harness && uv run --with pyyaml python scripts/task_inventory.py ~/ple
```

This rewrites `dev-results/task_inventory.md` with the real `world`/`cpus`/
`memory_mb` columns. Pick the two lightest tasks **other than**
`footing-settlement-verification` — one `checks`, one `checks-judge`, so all
three grading kinds are covered (footing is `rubric`). Substitute them for
`<TASK2>,<TASK3>` below. Until the inventory runs, use
`mv-conveyance-study,eor-review-corrections` (one `checks`, one
`checks-judge`).

## 5. Pilot: 3 tasks × 3 candidates, Opus 5.5 judge

For each candidate, point `submission.yaml` at it, run, then restore:

```bash
cd ~/ple
for M in google-cloud/gemini-3.8-flash google-cloud/gemini-4-argon google-cloud/claude-opus-5-5; do
  ID=${M#google-cloud/}
  git -C ~/ple-harness diff --quiet -- submission.yaml || { echo 'submission.yaml dirty; aborting'; break; }
  sed -i '' "s|^model_api:.*|model_api: $M|" ~/ple-harness/submission.yaml
  caffeinate -dims uv run python eval/run.py ~/ple-harness \
    --env-file ~/.ple-local.env --trials 1 \
    --tasks footing-settlement-verification,<TASK2>,<TASK3> \
    --no-export --out "runs/pilot-$ID" \
    && cp "runs/pilot-$ID/results.json" "runs/pilot-$ID-results.json"
  git -C ~/ple-harness checkout -- submission.yaml
done
```

- `--no-export` keeps the entry's `artifacts/` untouched (provenance rule:
  only the final frozen-SHA run may write there).
- `--out` keeps the three runs separate.
- The judge resolves automatically through `MODEL_PROXY_URL` and requests
  `claude-opus-5-5-judge` (fallback to Claude Opus 5 on refusal, as on the
  leaderboard).
- Only `footing-settlement-verification`'s task image exists locally (the
  Docker VM disk was reset on 2026-12-19; everything else rebuilds on first
  use — budget up to an hour of build per task before its trial starts).

## 6. Compare and decide

```bash
for f in runs/pilot-*-results.json; do
  python3 -c "import json,sys; d=json.load(open('$f')); print(d['model'], d['score'], d['judge_model'])"
done
```

Pick the best-scoring candidate whose 29-task cost projection (tokens from
`results.json` × Vertex pricing) fits the budget. Restore the entry's model
afterwards: `git -C ~/ple-harness checkout -- submission.yaml`.

## 7. Judge consistency: re-grade saved artifacts with the Opus judge (D2-A)

The cross-model table needs ONE judge. Every run graded so far used the
entry's own model as judge (no `MODEL_PROXY_URL` was set). Once the proxy is
live, re-grade saved deliverables without re-running the model:

```bash
# scratch copy so the entry's real artifacts/ can never be touched
rsync -a --exclude .git ~/ple-harness/ /tmp/ple-harness-regrade/
cd ~/ple
uv run python eval/run.py --artifacts /tmp/ple-harness-regrade \
  --env-file ~/.ple-local.env --out runs/regrade-opus
```

- `--artifacts <entry dir>` reviews the entry's `artifacts/`, replays each
  task's captured deliverables into a fresh container, and grades them with
  the judge from the environment: with `MODEL_PROXY_URL` set that is
  `claude-opus-5-5-judge` (the leaderboard's judge, with the same
  refuse-once fallback). No model run, no token cost beyond grading.
- Results go to `runs/regrade-opus/results.json`; the entry's `artifacts/` is
  only read (verified in `eval/run.py: replay()` — it calls
  `artifacts.review_directory` read-only and writes to `--out`).
- `--tasks <id,id>` limits the re-grade to the cross-model subset.
- Delete the scratch copy afterwards.

## 8. gemini-3.8-flash free-tier limits (D2-B)

The static docs page (`ai.google.dev/gemini-api/docs/rate-limits`) renders its
per-model interactive RPM/RPD/TPM tables with JavaScript; only its Batch API
tables are static (3.8 Flash: 3,000,000 batch-enqueued tokens — not applicable
to this harness). Two zero-cost ways to get the real numbers:

1. Bob opens <https://aistudio.google.com/rate-limit> while logged in — it
   shows the live per-project limits for every model.
2. The first 429 the batch hits names the exact metric and limit in its body
   (as the probe's 429s did for the paid-only models); the harness retries
   through it, so nothing is lost.

Batch sizing rule until then: one task's harness conversation re-sends its
context every turn (~4 M input tokens per task in the flash-lite runs, most
of them cache hits), so the binding free-tier limit is usually TPM, not RPM.
Run `--trials 1` (one task at a time, already the default with the proxy
absent), watch the first task's wall time, and if a 429 names an RPD limit,
split the 29 tasks across evenings at `RPD / requests-per-task` per evening —
count requests per task from the transcript log lines of the first task.

## Freeze rule (docs/artifacts.md)

The artifacts manifest's harness digest covers every repo file except
`artifacts/` and `.env`; only README, LICENSE and CHANGELOG changes are
exempt. Therefore:

- All `scripts/` and `dev-results/` changes must land on main **before** the
  final eval run; anything merged after would change the digest and force a
  re-run.
- After the final run starts, the only thing that may be committed is README.
- Post-run notes (scores, figures data, writeup fragments) live outside the
  repo, e.g. `~/ple-notes/`.
