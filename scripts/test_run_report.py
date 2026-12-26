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

"""Unit tests for scripts/run_report.py on a synthetic run fixture."""

import importlib.util
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "run_report", HERE / "run_report.py"
)
run_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_report)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def make_run(root, name, model, tasks, log_lines):
  """Builds a synthetic run dir; `tasks` mirrors results.json rows."""
  run = root / name
  for task in tasks:
    trial = run / task["trial"]
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "trajectory.json").write_text(json.dumps({
        "steps": [{"source": "agent"}, {"source": "tool"},
                  {"source": "agent"}]
    }))
    (trial / "harness.log").write_text("\n".join(log_lines) + "\n")
  (run / "results.json").write_text(json.dumps({
      "submission": "test", "model": model, "tasks": tasks,
      "mean": 0.5,
  }))
  return run


def main() -> int:
  with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    run_a = make_run(
        root, "run-a", "google-cloud/gemini-3.8-flash",
        [
            {"id": "wind", "score": 0.6, "seconds": 120.0,
             "trial": "attempt1/jobs/dev/wind__t1",
             "tokens": {"input": 1000000, "cache": 400000, "output": 10000}},
            {"id": "seismic", "score": 0.0, "seconds": 60.0,
             "trial": "attempt1/jobs/dev/seismic__t1",
             "tokens": None},
        ],
        [
            "gate: round=1 rows=8 fail=0 missing=0",
            "gate: round=2 rows=8 fail=1 missing=0",
            "register: rows=12 docs_cited=10 docs_uncited=1 dead_cited=1",
            "verifier: PASS",
            "verifier: FAIL wind limit",
            "finalize: forced final answer",
        ],
    )
    report = run_report.load_run(run_a)

    check("model matched to 3.8-flash", report["key"] == "gemini-3.8-flash")
    by_id = {row["id"]: row for row in report["rows"]}
    wind, seismic = by_id["wind"], by_id["seismic"]
    # fresh input = input - cache = 600k at 0.75/1M + 400k cached at 0.075/1M
    # + 10k out at 3.75/1M
    expected_paid = (600000 * 0.75 + 400000 * 0.075 + 10000 * 3.75) / 1e6
    expected_locked = (600000 * 1.5 + 400000 * 0.15 + 10000 * 7.5) / 1e6
    check("wind cost_paid matches promo price",
          abs(wind["cost_paid"] - expected_paid) < 1e-9)
    check("wind cost_stage2 matches locked price",
          abs(wind["cost_stage2"] - expected_locked) < 1e-9)
    check("wind fresh input = input - cache", wind["input"] - wind["cache"] == 600000)
    check("missing tokens -> no cost, never a guess",
          seismic["cost_paid"] is None and seismic["input"] is None)
    check("model calls counted from trajectory", wind["calls"] == 2)
    check("gate rounds = max round seen", wind["gate_rounds"] == 2)
    check("register line captured",
          "docs_uncited=1" in wind["register"])
    check("verifier counts and non-PASS",
          wind["verifier"] == 2 and wind["verifier_non_pass"] == 1)
    check("finalize marker seen", wind["finalize"] is True)

    unpriced = make_run(
        root, "run-b", "gemini/gemini-flash-lite-latest",
        [{"id": "heat", "score": 0.207, "seconds": 30.0,
          "trial": "attempt1/jobs/dev/heat__t1",
          "tokens": {"input": 500000, "cache": 0, "output": 5000}}],
        ["verifier: PASS"],
    )
    report_b = run_report.load_run(unpriced)
    check("unpriced model -> costs '-'",
          report_b["key"] is None and report_b["rows"][0]["cost_paid"] is None)

    # Markdown rendering: totals row, "-" cells, side-by-side deltas
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
      run_report.task_table(report_a := run_report.load_run(run_a))
      run_report.delta_table([report_a, report_b])
    text = buf.getvalue()
    check("totals row present", "**total**" in text)
    check("missing tokens render as -", "| - | - |" in text)
    check("score delta column present", "run-a→run-b" in text)

    # cached > input -> cost suppressed (never guess)
    check("cached>input cost suppressed",
          run_report.cost_usd({"input": 10, "cache": 20, "output": 1},
                              run_report.LOCKED_USD_PER_1M,
                              "gemini-3.8-flash") is None)

    # Real console format: the evaluator writes every session.log line as
    # "harness: <text>" (kit relay._notes), so markers are not at line start
    run_c = root / "run-c"
    trial = run_c / "attempt1/jobs/dev/wind__t1"
    (trial / "agent").mkdir(parents=True)
    (trial / "agent" / "trajectory.json").write_text(json.dumps({
        "steps": [
            {"source": "agent"},
            {"source": "agent", "tool_calls": [
                {"tool_call_id": "1", "function_name": "view_image"}]},
            {"source": "agent", "tool_calls": [
                {"tool_call_id": "2", "function_name": "exec"}]},
            {"source": "agent", "tool_calls": [
                {"tool_call_id": "3", "function_name": "view_image"}]},
        ]
    }))
    (trial / "ple-harness.txt").write_text("\n".join([
        "harness: plan: design the deck",
        "... [3 log line(s) cut here] ...",
        "harness: gate: round=1 rows=8 fail=0 missing=0",
        "harness: clauses: round=1 rows=86 clauses=41 missing=3"
        " docs_uncited=2 decided=0 none=0 needs_check=0",
        "harness: clauses: round=2 rows=90 clauses=41 missing=0"
        " docs_uncited=0 decided=12 none=1 needs_check=0",
        "harness: register: rows=86 docs_cited=80 docs_uncited=2"
        " dead_cited=0",
        "harness: review: items=12 kept=10 dropped=2 unverified=1",
        "harness: register_suspect before=11 after=3 rows=90",
        "harness: verifier: PASS",
        "harness: finalize: forced final answer",
        "serve status=ok",
    ]) + "\n")
    (run_c / "results.json").write_text(json.dumps({
        "submission": "test", "model": "google-cloud/gemini-3.8-flash",
        "tasks": [{"id": "wind", "score": 0.5, "seconds": 100.0,
                   "trial": "attempt1/jobs/dev/wind__t1",
                   "tokens": {"input": 10, "cache": 0, "output": 1}}],
    }))
    row_c = run_report.load_run(run_c)["rows"][0]
    check("prefixed gate line parsed", row_c["gate_rounds"] == 1)
    check("prefixed register line captured",
          "docs_uncited=2" in row_c["register"])
    check("clause rounds = max round seen", row_c["clause_rounds"] == 2)
    check("prefixed verifier line parsed",
          row_c["verifier"] == 1 and row_c["verifier_non_pass"] == 0)
    check("finalize found behind the prefix", row_c["finalize"] is True)
    check("images viewed counted from trajectory", row_c["images"] == 2)
    check("review kept/dropped parsed",
          row_c["review"] == "10/2")
    check("register_suspect before/after parsed",
          row_c["suspects"] == "11→3")

  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(f"{'PASS' if ok else 'FAIL'}: {name}")
  print(f"\nrun_report tests: {len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
