# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""D9-A: cost-and-depth report for one or more eval run directories.

READ-ONLY: opens every file for reading, writes nothing. Run on the machine
holding the runs (the Mac or the VM), then paste the printed markdown back:

    python3 scripts/run_report.py ~/ple/runs/ple-harness-20261221-152940
    python3 scripts/run_report.py ~/ple/runs/<dirA> ~/ple/runs/<dirB>

Per task it prints one markdown row:
    task | score | seconds | input | cached | output | cost_stage2 |
    cost_paid | model calls | gate rounds | register line | verifier
    verdicts | finalize?
followed by a totals row; with two or more run directories it also prints a
side-by-side score table with the deltas between consecutive runs.

Token field meaning (kit 40357c9, eval/run.py): a results.json row's
`tokens` dict copies the trial's result.json usage block
`agent_result.n_{input,cache,output}_tokens` — the cumulative counts the
model gateway reported in usage messages over the whole task. `input`
counts every prompt token reported, including tokens served from cache;
`cache` is the served-from-cache subset; `output` the generated tokens.
Fresh input is therefore `input - cache`: billed at the full input rate,
while the cached subset is billed at the cache rate. Any missing count
prints "-" — never a guess, and a task with no usage block costs "-".

cost_stage2 uses Kaggle's LOCKED price table (USD per 1M tokens,
input/output/cached); cost_paid uses what Bob actually pays now
(gemini-3.8-flash promo 0.75/3.75/0.075 until Dec 31, everything else at
the locked price). Models outside the tables (e.g. flash-lite dev runs)
print "-" in both cost columns.
"""

import json
import pathlib
import sys

# USD per 1M tokens: (input, output, cached) — Kaggle's locked Stage-2 table
LOCKED_USD_PER_1M = {
    "gemini-4-neon": (3.0, 15.0, 0.15),
    "gemini-4-hydrogen": (1.5, 7.5, 0.075),
    "gemini-3.8-flash": (1.5, 7.5, 0.15),
    "gemini-4-carbon": (4.0, 20.0, 0.20),
    "gemini-4-argon": (4.0, 20.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
}
# What Bob pays now: 3.8-flash promo until Dec 31, others at locked price
PAID_USD_PER_1M = {
    **LOCKED_USD_PER_1M,
    "gemini-3.8-flash": (0.75, 3.75, 0.075),
}
# Substrings looked up in the run's `model` string, most specific first
PRICE_KEYS = (
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-argon",
    "gemini-3.8-flash",
    "claude-opus-5-5",
)


def price_key(model):
  """Matches a run's `model` string against the priced table keys.

  Args:
    model: The run's `model` value from results.json (any dialect).

  Returns:
    The matching table key, or None when the model is not priced (missing
    data prints "-", never a guess).
  """
  text = str(model or "").lower()
  for key in PRICE_KEYS:
    if key in text:
      return key
  return None


def cost_usd(tokens, table, key):
  """Computes a task's cost in USD from its token counts.

  Fresh input = input - cached is billed at the input rate, the cached
  subset at the cache rate, output at the output rate.

  Args:
    tokens: The results.json row's `tokens` dict (input/cache/output).
    table: One of the two USD-per-1M price tables.
    key: The matched price key, or None.

  Returns:
    The cost in USD, or None when tokens or the price key are missing, or
    when cached exceeds input (which would mean the counts are not
    understood — never guess).
  """
  if not key or not isinstance(tokens, dict):
    return None
  try:
    inp = float(tokens.get("input"))
    cache = float(tokens.get("cache"))
    out = float(tokens.get("output"))
  except (TypeError, ValueError):
    return None
  fresh = inp - cache
  if fresh < 0:
    return None
  rates = table[key]
  return (fresh * rates[0] + out * rates[1] + cache * rates[2]) / 1e6


def scan_log(trial):
  """Extracts harness log markers from a trial directory.

  Args:
    trial: The trial directory path, or None (when results.json names no
      trial directory).

  Returns:
    A dict with `gate_rounds` (max `gate: round=k` seen), `register` (the
    last `register:` line), `verifier` and `verifier_non_pass` counts, and
    `finalize` (whether a `finalize:` line exists). Values degrade to
    None/0/"" when no transcript is found.
  """
  out = {
      "gate_rounds": None,
      "register": "",
      "verifier": 0,
      "verifier_non_pass": 0,
      "finalize": False,
  }
  if trial is None or not trial.is_dir():
    return out
  for path in sorted(trial.rglob("*")):
    if not path.is_file() or path.suffix not in (".txt", ".log", ".jsonl"):
      continue
    if path.name == "test-stdout.txt":
      continue
    try:
      text = path.read_text(errors="replace")
    except OSError:
      continue
    for line in text.splitlines():
      if line.startswith("gate: round="):
        try:
          found = int(line[len("gate: round="):].split("]", 1)[0]
                     .split(",", 1)[0].split(" ", 1)[0])
        except ValueError:
          continue
        out["gate_rounds"] = max(out["gate_rounds"] or 0, found)
      elif line.startswith("register: "):
        out["register"] = line[len("register: "):][:80]
      elif line.startswith("verifier:"):
        out["verifier"] += 1
        if "PASS" not in line[:30] and line[len("verifier:"):].strip():
          out["verifier_non_pass"] += 1
      elif line.startswith("finalize:"):
        out["finalize"] = True
  return out


def count_model_calls(trial):
  """Counts the agent turns in a trial's trajectory.json.

  Args:
    trial: The trial directory path.

  Returns:
    The number of steps with `source == "agent"` (one model call each), or
    None when the trajectory is missing or unreadable.
  """
  path = trial / "agent" / "trajectory.json"
  if not path.is_file():
    return None
  try:
    data = json.loads(path.read_text(errors="replace"))
  except (OSError, ValueError):
    return None
  steps = data.get("steps") if isinstance(data, dict) else None
  if not isinstance(steps, list):
    return None
  return sum(
      1 for step in steps
      if isinstance(step, dict) and step.get("source") == "agent"
  )


def fmt(value, digits=None, scale=None):
  """Formats a number for a markdown cell, "-" for missing values."""
  if value is None:
    return "-"
  if isinstance(value, str):
    return value
  if digits is not None:
    return f"{value:.{digits}f}"
  if scale is not None:
    return f"{value * scale:.2f}"
  return str(value)


def num(value):
  """Returns a float when `value` is a real number, else None."""
  return float(value) if isinstance(value, (int, float)) else None


def load_run(run_dir):
  """Reads one run directory into a per-task record list.

  Args:
    run_dir: Path to an eval run directory (contains results.json and the
      trial directories).

  Returns:
    A dict with `name`, `model`, `rows` (one per task, sorted by id): each
    row carries score, seconds, tokens, both costs, model calls, gate
    rounds, the register line, verifier counts and the finalize marker.
  """
  run = pathlib.Path(run_dir).expanduser().resolve()
  data = {}
  path = run / "results.json"
  if path.is_file():
    try:
      data = json.loads(path.read_text(errors="replace"))
    except (OSError, ValueError):
      data = {}
  key = price_key(data.get("model"))
  rows = []
  for task in data.get("tasks") or []:
    if not isinstance(task, dict):
      continue
    tokens = task.get("tokens") or None
    trial = run / task["trial"] if task.get("trial") else None
    marks = scan_log(trial)
    calls = count_model_calls(trial)
    rows.append({
        "id": str(task.get("id", "?")),
        "score": num(task.get("score")),
        "seconds": num(task.get("seconds")),
        "input": num((tokens or {}).get("input")),
        "cache": num((tokens or {}).get("cache")),
        "output": num((tokens or {}).get("output")),
        "cost_stage2": cost_usd(tokens, LOCKED_USD_PER_1M, key),
        "cost_paid": cost_usd(tokens, PAID_USD_PER_1M, key),
        "calls": calls,
        "gate_rounds": marks["gate_rounds"],
        "register": marks["register"],
        "verifier": marks["verifier"],
        "verifier_non_pass": marks["verifier_non_pass"],
        "finalize": marks["finalize"],
    })
  rows.sort(key=lambda row: row["id"])
  return {
      "name": run.name,
      "model": str(data.get("model") or "?"),
      "key": key,
      "rows": rows,
  }


def task_table(run):
  """Prints the per-task markdown table plus a totals row for one run."""
  print(f"### {run['name']} — model `{run['model']}`")
  print()
  print("| task | score | seconds | input | cached | output | cost_stage2 |"
        " cost_paid | model calls | gate rounds | register line | verifier"
        " verdicts | finalize? |")
  print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
  totals = {"score": [], "seconds": 0.0, "input": 0.0, "cache": 0.0,
            "output": 0.0, "cost_stage2": 0.0, "cost_paid": 0.0,
            "calls": 0}
  for row in run["rows"]:
    for name in ("score",):
      if row[name] is not None:
        totals[name].append(row[name])
    for name in ("seconds", "input", "cache", "output", "cost_stage2",
                 "cost_paid", "calls"):
      if row[name] is not None:
        totals[name] += row[name]
    verdicts = "-"
    if row["verifier"] or row["verifier_non_pass"]:
      verdicts = (f"{row['verifier']}"
                  f" ({row['verifier_non_pass']} non-PASS)")
    cells = [
        row["id"],
        fmt(row["score"], digits=3),
        fmt(row["seconds"], digits=0),
        fmt(row["input"]),
        fmt(row["cache"]),
        fmt(row["output"]),
        fmt(row["cost_stage2"], digits=4),
        fmt(row["cost_paid"], digits=4),
        fmt(row["calls"]),
        fmt(row["gate_rounds"]),
        row["register"] or "-",
        verdicts,
        "yes" if row["finalize"] else "no",
    ]
    print("| " + " | ".join(str(c) for c in cells) + " |")
  if not run["rows"]:
    print("| (no results.json rows) | - | - | - | - | - | - | - | - | - | - |"
          " - | - |")
    return
  mean = sum(totals["score"]) / len(totals["score"]) if totals["score"] else None
  cells = [
      "**total**",
      fmt(mean, digits=3) + (f" (mean of {len(totals['score'])})" if mean is not None else ""),
      fmt(totals["seconds"], digits=0),
      fmt(totals["input"]),
      fmt(totals["cache"]),
      fmt(totals["output"]),
      fmt(totals["cost_stage2"], digits=4),
      fmt(totals["cost_paid"], digits=4),
      fmt(totals["calls"]),
      "-",
      "-",
      "-",
      "-",
  ]
  print("| " + " | ".join(str(c) for c in cells) + " |")


def delta_table(runs):
  """Prints the side-by-side score table with consecutive-run deltas."""
  print()
  print("## Score deltas")
  print()
  ids = []
  seen = set()
  for run in runs:
    for row in run["rows"]:
      if row["id"] not in seen:
        seen.add(row["id"])
        ids.append(row["id"])
  header = "| task |" + "".join(f" {run['name']} |" for run in runs)
  if len(runs) > 1:
    header += "".join(
        f" Δ {first['name']}→{second['name']} |"
        for first, second in zip(runs, runs[1:])
    )
  print(header)
  print("|---" * (len(header.split("|")) - 2) + "|")
  scores = {run["name"]: {} for run in runs}
  for run in runs:
    for row in run["rows"]:
      if row["score"] is not None:
        scores[run["name"]][row["id"]] = row["score"]
  for task_id in ids:
    cells = [task_id]
    for run in runs:
      cells.append(fmt(scores[run["name"]].get(task_id), digits=3))
    for first, second in zip(runs, runs[1:]):
      a = scores[first["name"]].get(task_id)
      b = scores[second["name"]].get(task_id)
      cells.append(
          fmt(b - a, digits=3) if a is not None and b is not None else "-"
      )
    print("| " + " | ".join(str(c) for c in cells) + " |")
  means = []
  for run in runs:
    values = [row["score"] for row in run["rows"] if row["score"] is not None]
    means.append(sum(values) / len(values) if values else None)
  cells = ["**mean**"]
  cells += [fmt(mean, digits=3) for mean in means]
  for first, second in zip(means, means[1:]):
    cells.append(
        fmt(second - first, digits=3)
        if first is not None and second is not None else "-"
    )
  print("| " + " | ".join(str(c) for c in cells) + " |")


def main() -> int:
  if len(sys.argv) < 2:
    print(__doc__)
    return 1
  runs = [load_run(arg) for arg in sys.argv[1:]]
  for run in runs:
    task_table(run)
    print()
  if len(runs) > 1:
    delta_table(runs)
  return 0


if __name__ == "__main__":
  sys.exit(main())
