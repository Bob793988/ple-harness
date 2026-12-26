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

"""Tests for scripts/make_figures.py.

The fig1 step-order check runs against the REAL harness.py of this repository;
the figure data logic runs on synthetic CSV, causes and results fixtures. Every
written PNG must be exactly 800 px wide (Pillow is a harness dependency).
"""

import importlib.util
import json
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location(
    "make_figures", HERE / "make_figures.py"
)
make_figures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_figures)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def png_width(path):
  """Returns the pixel width of a PNG, or None when unreadable."""
  try:
    from PIL import Image
    with Image.open(path) as image:
      return image.size[0]
  except Exception:  # pylint: disable=broad-except
    return None


def main() -> int:
  with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    out = root / "figs"
    out.mkdir()

    # fig1: the step order must match the REAL harness.py _solve.
    harness = REPO / "harness.py"
    check("harness.py present", harness.is_file())
    if harness.is_file():
      check("fig1 step order matches real harness.py",
            make_figures.verify_solve_order(harness) == [])
    broken = root / "harness-broken.py"
    broken.write_text(
        "async def _solve(session):\n"
        "  plan = await agent()\n"
        "  await run_reviewer()\n"
        "  await run_gate()\n"
        "\nasync def solve(session):\n  pass\n")
    problems = make_figures.verify_solve_order(broken)
    check("fig1 order check catches a broken order", len(problems) > 0)

    path = make_figures.fig1Architecture(out, harness=harness
                                         if harness.is_file() else None)
    check("fig1 written at 800 px", png_width(path) == 800)

    # CSV reading and plateau detection
    csv_path = root / "snapshots.csv"
    csv_path.write_text(
        "task,snapshot,minutes_since_start,cumulative_calls,prompt_tokens,"
        "cached_tokens,output_tokens,cost_usd,p,hard_gate,objective,score\n"
        "task-a,26_0910,10,42,1,1,1,0.01,,,,0.2\n"
        "task-a,26_0920,20,84,1,1,1,0.02,,,,0.5\n"
        "task-a,26_0930,30,126,1,1,1,0.03,,,,0.5\n"
        "task-a,26_0940,40,168,1,1,1,0.04,,,,0.4\n"
        "task-b,26_0915,15,50,1,1,1,0.01,,,,,-\n")
    rows = make_figures.read_csv_rows(csv_path)
    check("csv rows grouped by task", sorted(rows) == ["task-a", "task-b"])
    points = rows["task-a"]
    check("csv numeric score parsed", points[0]["score"] == 0.2)
    check("csv missing score stays None", rows["task-b"][0]["score"] is None)
    check("plateau is the earliest best-score x",
          make_figures.plateau_x(points, "minutes_since_start") == 20.0)
    check("plateau with no usable points is None",
          make_figures.plateau_x(rows["task-b"], "minutes_since_start")
          is None)

    path = make_figures.fig2ScoreVsCost(out, csv_path)
    check("fig2 written at 800 px", png_width(path) == 800)
    path = make_figures.fig2ScoreVsCost(out, root / "missing.csv")
    check("fig2 with no data still writes 800 px", png_width(path) == 800)

    # causes, results and grouping
    dev_set = root / "dev_set.yaml"
    dev_set.write_text(
        "tasks:\n- id: task-a\n  grading: checks\n- id: task-b\n"
        "  grading: rubric\n- id: task-c\n  grading: checks\n- id: task-d\n"
        "  grading: rubric\n")
    check("dev task ids read", make_figures.load_dev_tasks(dev_set) ==
          ["task-a", "task-b", "task-c", "task-d"])
    check("dev task ids missing file -> []",
          make_figures.load_dev_tasks(root / "none.yaml") == [])

    causes = root / "causes.txt"
    causes.write_text(
        "# comment\ntask-a: unit conversion error\n\ntask-b: missing file\n"
        "bad line without colon\n")
    check("causes parsed, comments and bad lines skipped",
          make_figures.load_causes(causes) ==
          {"task-a": "unit conversion error", "task-b": "missing file"})

    results_a = root / "results-a.json"
    results_a.write_text(json.dumps({"tasks": [
        {"id": "task-a", "score": 0.5, "measured": True},
        {"id": "task-b", "score": 0.0, "measured": True}]}))
    results_b = root / "results-b.json"
    results_b.write_text(json.dumps({"tasks": [
        {"id": "task-a", "score": 0.9, "measured": True}]}))
    results = make_figures.load_results([results_a, results_b])
    check("results merged, later file overrides score",
          results["task-a"]["score"] == 0.9 and results["task-a"]["measured"])
    check("results: unmeasured task not run",
          not results.get("task-c", {}).get("measured", False))

    groups = make_figures.group_tasks(
        ["task-a", "task-b", "task-c", "task-d"],
        {"task-a": "unit conversion error"},
        {"task-a": {"measured": True, "score": 0.5},
         "task-b": {"measured": True, "score": 0.0}})
    check("group: cause from the CENCOM file",
          groups.get("unit conversion error") == ["task-a"])
    check("group: measured task without cause is unclassified",
          groups.get("unclassified") == ["task-b"])
    check("group: no result is not run",
          sorted(groups.get("not run", [])) == ["task-c", "task-d"])

    path = make_figures.fig3Failures(
        out, dev_set, [results_a, results_b], causes)
    check("fig3 written at 800 px", png_width(path) == 800)
    path = make_figures.fig3Failures(out, root / "none.yaml", [], causes)
    check("fig3 with no dev set writes 800 px", png_width(path) == 800)

  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS " if ok else "FAIL ") + name)
  print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
