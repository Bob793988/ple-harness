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

"""D14: read-only score-and-metrics table for one eval run directory.

    python3 scripts/collect_results.py ~/ple/runs/ple-harness-20261227-1015

Per task it prints one plain-text row:
    task | score | p (mean_p) | hard-gate rate | objective raw |
    wrong register rows | missing hard families | minutes |
    model calls | prompt | cached | output

`score`, `seconds` and the token counts come from the run's results.json;
`p`, the hard-gate rate, the raw objective, the wrong register rows and
the missing hard families come from the trial's verifier/metrics.json
when it exists, matched tolerantly over the common spellings. Any value
that is absent prints "-": never a guess. The script only ever prints
these numbers of ours — never an answer key, a grader file, or any other
file content.
"""

import json
import pathlib
import sys

# metrics.json key spellings tried in order, most specific first
METRIC_KEYS = {
    "p": ("mean_p", "p_mean", "p", "precision"),
    "hard_gate": ("hard_gate_rate", "hard_pass_rate", "hard_rate",
                  "hard_gate", "h"),
    "objective": ("objective_raw", "raw_objective", "objective", "obj"),
    "wrong_rows": ("wrong_register_rows", "wrong_rows", "wrong"),
    "missing_hard": ("missing_hard_families", "missing_families",
                     "missing_hard"),
}


def load_json(path):
  """Reads a JSON file, returning {} when it is missing or unreadable.

  Args:
    path: Path to a JSON file, or None.

  Returns:
    The parsed JSON object, or an empty dict.
  """
  if path is None or not path.is_file():
    return {}
  try:
    data = json.loads(path.read_text(errors="replace"))
  except (OSError, ValueError):
    return {}
  return data if isinstance(data, dict) else {}


def metric(metrics, names):
  """Looks a metric up in a metrics dict by any of its spellings.

  Args:
    metrics: The parsed verifier/metrics.json dict (or {}).
    names: The key spellings to try, in order.

  Returns:
    The first value that is a real number (bool excluded), else None.
  """
  for name in names:
    value = metrics.get(name)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
      return float(value)
  return None


def count_model_calls(trial):
  """Counts the agent turns in a trial's trajectory.json.

  Args:
    trial: The trial directory path, or None.

  Returns:
    The number of steps with `source == "agent"`, or None when the
    trajectory is missing or unreadable.
  """
  if trial is None:
    return None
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


def fmt(value, digits=None):
  """Formats a number for a table cell, "-" for missing values."""
  if value is None:
    return "-"
  if digits is not None:
    return f"{value:.{digits}f}"
  if isinstance(value, float) and value == int(value):
    return str(int(value))
  return str(value)


def load_run(run_dir):
  """Reads one run directory into per-task rows.

  Args:
    run_dir: Path to an eval run directory (contains results.json and the
      trial directories).

  Returns:
    A dict with `name`, `model` and `rows`: one dict per task, sorted by
    id, carrying score, metrics, minutes, model calls and tokens.
  """
  run = pathlib.Path(run_dir).expanduser().resolve()
  data = load_json(run / "results.json")
  rows = []
  for task in data.get("tasks") or []:
    if not isinstance(task, dict):
      continue
    tokens = task.get("tokens") or {}
    trial = run / task["trial"] if task.get("trial") else None
    metrics = (load_json(trial / "verifier" / "metrics.json")
               if trial is not None else {})
    seconds = task.get("seconds")
    rows.append({
        "id": str(task.get("id", "?")),
        "score": task.get("score")
        if isinstance(task.get("score"), (int, float)) else None,
        "p": metric(metrics, METRIC_KEYS["p"]),
        "hard_gate": metric(metrics, METRIC_KEYS["hard_gate"]),
        "objective": metric(metrics, METRIC_KEYS["objective"]),
        "wrong_rows": metric(metrics, METRIC_KEYS["wrong_rows"]),
        "missing_hard": metric(metrics, METRIC_KEYS["missing_hard"]),
        "minutes": seconds / 60.0
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
        else None,
        "calls": count_model_calls(trial),
        "input": tokens.get("input")
        if isinstance(tokens.get("input"), (int, float)) else None,
        "cache": tokens.get("cache")
        if isinstance(tokens.get("cache"), (int, float)) else None,
        "output": tokens.get("output")
        if isinstance(tokens.get("output"), (int, float)) else None,
    })
  rows.sort(key=lambda row: row["id"])
  return {
      "name": run.name,
      "model": str(data.get("model") or "?"),
      "rows": rows,
  }


def print_table(run):
  """Prints the per-task plain-text table plus a totals row for one run."""
  print(f"### {run['name']} — model `{run['model']}`")
  print()
  print("task | score | p | hard-gate | objective | wrong rows |"
        " missing hard | minutes | calls | prompt | cached | output")
  print("-" * 100)
  totals = {"score": [], "input": 0, "cache": 0, "output": 0}
  for row in run["rows"]:
    if row["score"] is not None:
      totals["score"].append(row["score"])
    for name in ("input", "cache", "output"):
      if row[name] is not None:
        totals[name] += row[name]
    print(" | ".join([
        row["id"],
        fmt(row["score"], digits=3),
        fmt(row["p"], digits=3),
        fmt(row["hard_gate"], digits=3),
        fmt(row["objective"], digits=3),
        fmt(row["wrong_rows"]),
        fmt(row["missing_hard"]),
        fmt(row["minutes"], digits=1),
        fmt(row["calls"]),
        fmt(row["input"]),
        fmt(row["cache"]),
        fmt(row["output"]),
    ]))
  if not run["rows"]:
    print("(no results.json rows)")
    return
  mean = (sum(totals["score"]) / len(totals["score"])
          if totals["score"] else None)
  print("-" * 100)
  print(" | ".join([
      "total",
      fmt(mean, digits=3) + (
          f" (mean of {len(totals['score'])})" if mean is not None else ""),
      "-", "-", "-", "-", "-", "-",
      fmt(totals["input"]),
      fmt(totals["cache"]),
      fmt(totals["output"]),
  ]))


def main() -> int:
  if len(sys.argv) != 2:
    print(__doc__)
    return 1
  print_table(load_run(sys.argv[1]))
  return 0


if __name__ == "__main__":
  sys.exit(main())
