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

"""D4: extracts the failure-analysis table from one eval run directory.

READ-ONLY: opens every file for reading, writes nothing. Run on the machine
holding the runs (the Mac), then paste the printed markdown back:

    python3 scripts/batch1_analysis.py ~/ple/runs/ple-harness-20261220-183640

Prints, per task, the D4 table row plus a JSON detail block (grade.json keys,
failed-check names, transcript marker counts) for the analysis writeup.
"""

import json
import pathlib
import sys

TIME_LIMIT_SEC = 21600  # 360-minute dev-set standard


def load_grade(verifier_dir: pathlib.Path) -> dict:
  """Reads grade.json and summarizes passed/total checks."""
  path = verifier_dir / "grade.json"
  if not path.exists():
    return {"present": False}
  try:
    data = json.loads(path.read_text(errors="replace"))
  except (json.JSONDecodeError, OSError) as exc:
    return {"present": True, "error": str(exc)[:200]}
  out: dict = {"present": True}
  checks = None
  if isinstance(data, dict):
    for key in ("checks", "results", "items", "tests"):
      if isinstance(data.get(key), list):
        checks = data[key]
        break
    out["score"] = data.get("score")
    out["keys"] = sorted(data)
  elif isinstance(data, list):
    checks = data
  if checks is not None:
    named = []
    for item in checks:
      if isinstance(item, dict):
        ok = item.get("passed", item.get("pass", item.get("ok")))
        named.append((item.get("name", item.get("id", "?")), bool(ok)))
      else:
        named.append((str(item)[:60], None))
    out["passed"] = sum(1 for _, ok in named if ok is True)
    out["total"] = len(named)
    out["failed"] = [n for n, ok in named if ok is not True]
  else:
    out["raw"] = json.dumps(data)[:1500]
  return out


def scan_transcript(trial: pathlib.Path) -> dict:
  """Counts harness markers in transcript-like files under the trial."""
  markers = {"plan": 0, "verifier": 0, "finalize": 0, "tool_calls": 0,
             "model_call_failed": 0, "context_full": 0}
  for path in trial.rglob("*"):
    if not path.is_file() or path.suffix not in (".txt", ".log", ".jsonl"):
      continue
    if path.name == "test-stdout.txt":
      continue
    try:
      text = path.read_text(errors="replace")
    except OSError:
      continue
    for line in text.splitlines():
      if line.startswith("plan:"):
        markers["plan"] += 1
      elif line.startswith("verifier:"):
        markers["verifier"] += 1
        if "PASS" not in line[:30] and line[len("verifier:"):].strip():
          markers["verifier_non_pass"] = markers.get(
              "verifier_non_pass", 0) + 1
      elif line.startswith("finalize:"):
        markers["finalize"] += 1
      elif line.startswith(("bash ", "read_file ", "write_file ")):
        markers["tool_calls"] += 1
      elif "model call failed" in line:
        markers["model_call_failed"] += 1
      elif "context full" in line:
        markers["context_full"] += 1
  return markers


def main() -> int:
  run = pathlib.Path(sys.argv[1]).expanduser().resolve()
  results = {}
  results_path = run / "results.json"
  if results_path.exists():
    data = json.loads(results_path.read_text(errors="replace"))
    for task in data.get("tasks", []):
      results[task["id"]] = task
  jobs = run / "attempt1" / "jobs" / "dev"
  trials = sorted(p for p in jobs.iterdir() if p.is_dir()) if jobs.is_dir() else []
  print("| id | score | checks passed/total | failed checks | seconds (of"
        " 21600) | tool calls | FINALIZE? | verifier lines (non-PASS) |")
  print("|---|---|---|---|---|---|---|---|")
  for trial in trials:
    tid = trial.name.split("__")[0]
    res = results.get(tid, {})
    verifier_dir = next(
        (d for d in trial.rglob("verifier") if d.is_dir()), None)
    grade = load_grade(verifier_dir) if verifier_dir else {"present": False}
    marks = scan_transcript(trial)
    seconds = res.get("seconds")
    cells = [
        tid,
        f"{res.get('score', '?')}" if res else "no results.json row",
        (f"{grade.get('passed', '?')}/{grade.get('total', '?')}"
         if grade.get("total") else "grade.json unreadable"),
        ", ".join(grade.get("failed", []))[:120] or "-",
        f"{seconds} ({seconds / TIME_LIMIT_SEC:.1%})" if seconds else "?",
        marks["tool_calls"],
        "yes" if marks["finalize"] else "NO",
        f"{marks['verifier']} ({marks.get('verifier_non_pass', 0)} non-PASS)",
    ]
    print("| " + " | ".join(str(c) for c in cells) + " |")
  print()
  for trial in trials:
    tid = trial.name.split("__")[0]
    verifier_dir = next(
        (d for d in trial.rglob("verifier") if d.is_dir()), None)
    print(f"### {tid}")
    print("```json")
    print(json.dumps({
        "grade": load_grade(verifier_dir) if verifier_dir else None,
        "markers": scan_transcript(trial),
        "results_row": results.get(tid, {}),
    }, indent=1)[:2500])
    print("```")
  return 0


if __name__ == "__main__":
  sys.exit(main())
