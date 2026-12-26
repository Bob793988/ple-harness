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

"""Unit tests for scripts/collect_results.py on a synthetic run fixture."""

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "collect_results", HERE / "collect_results.py"
)
collect_results = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect_results)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def main() -> int:
  with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    run = root / "run-full"
    trial = run / "attempt1/jobs/dev/wind__t1"
    (trial / "agent").mkdir(parents=True)
    (trial / "verifier").mkdir()
    (trial / "agent" / "trajectory.json").write_text(json.dumps({
        "steps": [{"source": "agent"}, {"source": "user"},
                  {"source": "agent"}]
    }))
    (trial / "verifier" / "metrics.json").write_text(json.dumps({
        "mean_p": 0.82, "hard_gate_rate": 1.0, "objective_raw": 0.71,
        "wrong_register_rows": 3, "missing_hard_families": 0,
    }))
    (run / "results.json").write_text(json.dumps({
        "submission": "test", "model": "google-cloud/gemini-3.8-flash",
        "tasks": [
            {"id": "wind", "score": 0.5, "seconds": 900.0,
             "trial": "attempt1/jobs/dev/wind__t1",
             "tokens": {"input": 1000000, "cache": 600000, "output": 20000}},
            {"id": "heat", "score": 0.0, "seconds": None, "trial": None,
             "tokens": None},
        ],
    }))
    report = collect_results.load_run(run)
    by_id = {row["id"]: row for row in report["rows"]}
    wind, heat = by_id["wind"], by_id["heat"]
    check("score from results.json", wind["score"] == 0.5)
    check("mean_p read from metrics.json", wind["p"] == 0.82)
    check("hard-gate rate read", wind["hard_gate"] == 1.0)
    check("objective raw read", wind["objective"] == 0.71)
    check("wrong register rows read", wind["wrong_rows"] == 3.0)
    check("missing hard families read", wind["missing_hard"] == 0.0)
    check("minutes = seconds / 60", abs(wind["minutes"] - 15.0) < 1e-9)
    check("model calls counted from trajectory", wind["calls"] == 2)
    check("token counts read",
          wind["input"] == 1000000 and wind["cache"] == 600000
          and wind["output"] == 20000)
    check("missing trial -> everything '-'",
          heat["p"] is None and heat["calls"] is None
          and heat["minutes"] is None and heat["input"] is None)

    # alternative key spellings and bad types
    metrics = collect_results.load_json(trial / "verifier" / "metrics.json")
    check("alternative p spelling",
          collect_results.metric({"p": 0.5}, collect_results.METRIC_KEYS["p"])
          == 0.5)
    check("bool is never a metric",
          collect_results.metric({"h": True},
                                 collect_results.METRIC_KEYS["hard_gate"])
          is None)
    check("non-numeric p ignored",
          collect_results.metric({"mean_p": "high", "p": 0.4},
                                 collect_results.METRIC_KEYS["p"]) == 0.4)
    check("missing metrics json -> {}",
          collect_results.load_json(trial / "verifier" / "nope.json") == {})

    # rendering: values present, "-" cells, totals row, no file contents
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
      collect_results.print_table(report)
    text = buf.getvalue()
    check("wind row carries score and metrics",
          "wind | 0.500 | 0.820 | 1.000 | 0.710 | 3 | 0 | 15.0 | 2" in text)
    check("heat row renders '-' cells", "| - | - | - | - | - | - | - | - |"
          in text or "heat | 0.000 | -" in text)
    check("totals row with mean and token sums",
          "total | 0.250 (mean of 2)" in text and "1000000" in text)
    check("no grader or file contents printed",
          "task.md" not in text and "submission.zip" not in text)

    empty = root / "run-empty"
    empty.mkdir()
    (empty / "results.json").write_text("{}")
    report_empty = collect_results.load_run(empty)
    check("empty run renders without rows", not report_empty["rows"])
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
      collect_results.print_table(report_empty)
    check("empty run prints a note, no crash", "no results.json rows"
          in buf2.getvalue())

  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(f"{'PASS' if ok else 'FAIL'}: {name}")
  print(f"\ncollect_results tests: {len(RESULTS) - len(failed)}/{len(RESULTS)}"
        " passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
