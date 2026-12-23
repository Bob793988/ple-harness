# GCE VM runbook (D5) — heavy work on `ple-harness-518306`

Heavy work (world-image rubric tasks, Opus pilot, the final 29-task run) runs
on a GCE VM; the Mac keeps only light checks tasks. Nothing here runs until
Bob's billing is active. All prices below are **indicative** — the Google
pricing pages render their tables with JavaScript, so verify each number with
the [pricing calculator](https://cloud.google.com/products/calculator) or the
console before relying on it.

## 1a. Create the VM

```bash
# the service account ple-eval already exists with roles/aiplatform.user and
# the budget alert is set (2026-12-22) - nothing to provision there
gcloud compute instances create ple-eval \
  --project=ple-harness-518306 --zone=us-central1-a \
  --machine-type=e2-standard-8 \
  --boot-disk-size=240GB --boot-disk-type=pd-balanced \
  --image-family=debian-12 --image-project=debian-cloud \
  --service-account=ple-eval@ple-harness-518306.iam.gserviceaccount.com \
  --scopes=cloud-platform
```

**Both last two flags are mandatory and travel together**: the
`--service-account` attaches the identity and `--scopes=cloud-platform`
authorizes it. Without the scope, ADC from the metadata server gets **403 on
Vertex** even though the role binding is correct.

- **Shape**: `e2-standard-8` (8 vCPU / 32 GB) matches the dev-set's biggest
  world task (6 CPU / 16.25 GB) with headroom for the proxy. `n2-standard-8`
  is ~2.6x the price for speed this workload does not need — task time is
  model thinking, not compute.
- **Region**: `us-central1`. `kit/model_proxy` resolves every sponsored model
  with `vertex_location: global`, so Claude needs no specific region.
- **Service account**: `roles/aiplatform.user` lets LiteLLM mint Vertex
  tokens through Application Default Credentials (the metadata server) —
  `kit/model_proxy/start.sh` needs no key file and no
  `gcloud auth application-default login` on the VM.
- **Disk**: 240 GB `pd-balanced` (trial quota `SSD_TOTAL_GB` is 250 — 240
  leaves headroom) holds a small group of ~17 GB world images at a time;
  run world-image tasks in small groups and **remove each group's images
  before pulling the next** (`docker image rm ...` / `docker builder prune
  -af`, then re-check `df -h /`).

## 1f. Free-trial quota (verified 2026-12-22)

The trial's live caps are: `E2_CPUS` **8**, `CPUS_ALL_REGIONS` **12**,
`SSD_TOTAL_GB` **250**. `e2-standard-8` (8 vCPU) fits `E2_CPUS` exactly, so
create no other E2 instance alongside it, and the 240 GB pd-balanced disk
stays under `SSD_TOTAL_GB`. Re-verify with:

```bash
gcloud compute regions describe us-central1 \
  --project=ple-harness-518306 \
  --format='table(quotas.metric,quotas.limit,quotas.usage)' | grep -i -E 'CPUS|SSD'
```

If a cap changes and 8 vCPU no longer fits, fall back to `e2-standard-4`
(4 vCPU / 16 GB): world tasks then run one at a time with `--trials 1`
(which the batch plan does anyway) and the proxy plus judge fit in the
remainder.

## 2. First boot, setup, preflight

```bash
gcloud compute ssh ple-eval --project=ple-harness-518306 --zone=us-central1-a
# on the VM:
gcloud auth print-access-token >/dev/null && echo ADC OK   # else the create command missed --scopes=cloud-platform
sudo bash ~/ple-harness/scripts/setup_vm.sh   # clones ~/ple and ~/ple-harness, installs docker+git+tmux; idempotent
git -C ~/ple-harness checkout main            # eval checkout stays on main (setup clones the default branch)
# fill MODEL_PROXY_KEY (openssl rand -hex 24) and HF_TOKEN:
chmod 600 ~/ple-local.env && nano ~/ple-local.env

cd ~/ple
set -a; source ~/ple-local.env; set +a
kit/model_proxy/start.sh > /tmp/model_proxy.log 2>&1 &
sleep 45 && tail -3 /tmp/model_proxy.log

# smoke test through the bridge gateway the containers will use:
curl -s --max-time 120 http://172.17.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $MODEL_PROXY_KEY" -H "Content-Type: application/json" \
  -d '{"model":"claude-opus-5-5","messages":[{"role":"user","content":"Reply OK."}],"max_completion_tokens":2000}' \
  | head -c 300
# if it hangs or refuses, switch MODEL_PROXY_URL to the VM's internal IP
# (hostname -I) and restart the proxy — then re-test.

bash ~/ple-harness/scripts/preflight.sh   # portable: skips the macOS-only checks
```

`preflight.sh` runs on Linux now: it checks the host disk (`/`), Docker, the
key, and the kernel probe; the Docker-Desktop VM-margin and Time-Machine
checks are macOS-only and skipped.

## 2c. Running eval inside tmux

```bash
tmux new -s eval        # detach: Ctrl-b d ; reattach: tmux attach -t eval
cd ~/ple
set -a; source ~/ple-local.env; set +a
kit/model_proxy/start.sh > /tmp/model_proxy.log 2>&1 &
cd ~/ple-harness && git pull origin main && git -C ~/ple-harness log --oneline -1
cd ~/ple

# Judge: with MODEL_PROXY_URL set, eval/run.py defaults to
# claude-opus-5-5-judge, which bills real money and must be enabled on the
# Vertex project. Set JUDGE_MODEL for every batch (a Gemini-judge route for
# cheap batches, the Opus judge when grading parity with the dev set
# matters), and record which judge the batch used in the artifacts commit
# message (step 2d).
export JUDGE_MODEL=<judge for this batch>

uv run python eval/run.py ~/ple-harness --trials 1 \
  --tasks <batch from the lead> --env-file ~/ple-local.env
```

SSH drops kill nothing: the proxy and the run live in the tmux session. Keep
one task per batch (lead-sized). World-image tasks run in **small groups**:
pull one group's images, run the group, then **remove the group's images and
prune Docker before pulling the next** (`docker image rm ...`,
`docker builder prune -af`, re-check `df -h /` — the 240 GB disk holds only
a handful of ~17 GB images with the tree and cache alongside).

## 2d. Getting artifacts back to the Mac (no GitHub creds on the VM)

```bash
# on the VM: note the commit the run used, and the judge the batch graded with
git -C ~/ple-harness log --oneline -1        # e.g. abc1234

# on the Mac: check out that exact commit in a worktree, never the eval checkout
git -C ~/ple-harness fetch origin && \
  git -C ~/ple-harness worktree add ~/ple-harness-stage abc1234
gcloud compute scp --recurse --zone=us-central1-a \
  ple-eval:~/ple-harness/artifacts ~/staged-artifacts
cp -R ~/staged-artifacts/. ~/ple-harness-stage/artifacts/
cd ~/ple-harness-stage && git add artifacts && git commit -m "artifacts: run <name> on <model>, judge <judge>"
git push origin HEAD:main                 # or a branch, per the lead
git -C ~/ple-harness worktree remove ~/ple-harness-stage
```

**Why the manifest digest stays valid**: the digest covers the harness tree's
tracked files (everything except `artifacts/` and `.env`). The VM ran at a
clean commit, so the manifest recorded that tree's digest; staging the
artifacts into a worktree of the *same commit* changes no tracked file, so
`kit check` recomputes the identical digest and the entry verifies.

## 2e. Cost control

```bash
gcloud compute instances stop ple-eval    # when idle; start with ... start
```

- A stopped VM bills **nothing** for vCPU or RAM.
- The **boot disk still bills while stopped**: 240 GB pd-balanced ≈ $9.6/month
  ≈ $0.32/day. Keep the disk; deleting it means a 30-minute rebuild per run.
- The default ephemeral external IP is free while stopped (a *static* IP
  bills — do not reserve one).
- **Gemini/Claude (Vertex) token spend is NOT covered by the $300 trial
  credit** — the credit pays for VM charges only. Token spend bills
  separately, governed by the pilot budget (alert $20, hard stop $30).

## 3. Estimated cost — 48-hour final run (indicative, verify before launch)

| Item | Rate (indicative) | Source | 48 h |
|---|---|---|---|
| `e2-standard-8` on-demand, us-central1 | ~$0.27/h | [Compute pricing](https://cloud.google.com/compute/all-pricing) | ~$13.00 |
| 240 GB `pd-balanced` | ~$0.040/GB-month (~$0.32/day) | [Disk pricing](https://cloud.google.com/compute/disks-image-pricing) | ~$0.64 |
| Egress (artifacts, ~512 MiB once) | first ~100 GB free, then ~$0.12/GB | [Network pricing](https://cloud.google.com/vpc/network-pricing) | ~$0.05 |
| **VM total** | | | **~$13.7 (≈330k VND)** |

Budget fit: the VM part of the run fits the 800k–1M VND envelope (~$31–39)
roughly three times over, leaving room for idle disk between batches
(~$0.32/day) and one re-run. The $300 trial credit covers **VM charges
only**; Gemini/Claude token spend on Vertex is not covered by the credit and
bills separately under the pilot budget.
