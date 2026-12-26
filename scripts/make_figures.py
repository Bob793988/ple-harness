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

"""D15/T2: the three write-up figures (matplotlib, requirements-dev.txt).

    python3 scripts/make_figures.py --out figures \
        --csv snapshots.csv --results dev-results-batch3.json \
        --causes failure-causes.txt

  fig1_architecture.png   flow of harness.py's _solve as it really is: which
                          steps are code, which are a model call, and which
                          model calls are blind to the worker's files. The
                          step order is read from _solve; pass --harness
                          harness.py to verify that order before drawing.
  fig2_score_vs_cost.png  from the CSV of scripts/grade_snapshots.py: one
                          line per task, the plateau (the earliest point
                          reaching the task's best score) marked. --x selects
                          the budget axis: minutes_since_start (default),
                          cumulative_calls or cost_usd.
  fig3_failures.png       all dev tasks from the kit's eval/dev_set.yaml,
                          grouped by failure cause. Causes come only from the
                          --causes text file CENCOM edits (one `task-id: cause`
                          per line) — the script never guesses a cause. Tasks
                          with no results.json row are shown as "not run";
                          tasks with results but no cause entry are shown as
                          "unclassified".

All figures are 800 px wide, use the colour-blind-safe Okabe-Ito palette with
text labels (never colour alone), have no decoration, and label every axis
with its unit. With missing data a figure says "no data" and never draws
invented points.
"""

import argparse
import csv
import json
import pathlib
import re
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

# Okabe-Ito colour-blind-safe palette.
CODE = "#0072B2"       # blue: harness code
MODEL = "#E69F00"      # orange: one model call
MODEL_CODE = "#009E73"  # bluish green: model call plus harness code
BLIND = "#CC79A7"      # reddish purple: model call blind to the work
GREY = "#999999"
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9",
           "#D55E00", "#F0E442", "#000000"]
WIDTH_IN = 8.0  # 800 px at 100 dpi
DPI = 100

# The _solve step order (harness.py), each: (key, title, kind). kind is one of
# "code", "model", "model+code", "blind". Verified against harness.py by
# verify_solve_order when --harness is given.
SOLVE_STEPS = [
    ("planner", "1. Planner\n[model, read-only tools]", "model"),
    ("docsweep", "2. Register doc sweep\n[code]", "code"),
    ("worker", "3. Worker\n[model, tools: writes deliverables]", "model"),
    ("search", "4. Design-space search\n[code; model fix messages]",
     "model+code"),
    ("ledger", "5. Ledger gate\n[model + code]", "model+code"),
    ("anchors", "6. Blind anchors\n[model, blind to deliverables]", "blind"),
    ("reviewer", "7. Blind reviewer\n[model, blind; code verifies quotes]",
     "blind"),
    ("clause", "8. Clause gate\n[model + code]", "model+code"),
    ("register", "9. Register gate\n[model + code]", "model+code"),
    ("verifier", "10. Verifier fix rounds\n[model: verifier + worker]",
     "model"),
    ("finalize", "11. Finalize\n[model, final message]", "model"),
]
# Markers searched, in order, inside _solve of harness.py. Each is a regex
# anchored to the statement's indentation so matches inside the nested gate
# function definitions do not count: only _solve's own top-level sequence.
SOLVE_MARKERS = [
    ("planner", r"^  plan = await agent\("),
    ("docsweep", r"DOC_SCAN"),
    ("worker", r"^  summary = await agent\(session, work,"),
    ("search", r"^  await run_search\(\)"),
    ("ledger", r"^  await run_gate\(\)"),
    ("anchors", r"^  if await run_anchors\(\):"),
    ("reviewer", r"^  await run_reviewer\(\)"),
    ("clause", r"^  await run_clause_gate\(\)"),
    ("register", r"^  await run_register_gate\(\)"),
    ("verifier", r"^  for _ in range\(MAX_FIX_ROUNDS\):"),
    ("finalize", r"to_work\(FINALIZE\)"),
]
DEV_ID_RE = re.compile(r"^- id:\s*(\S+)\s*$")


def no_data(fig, text="no data"):
  """Places a centered "no data" message on a figure and returns it.

  Args:
    fig: The matplotlib figure.
    text: The message to show.

  Returns:
    The figure, for chaining.
  """
  fig.text(0.5, 0.5, text, ha="center", va="center", fontsize=16,
           color=GREY)
  return fig


def verify_solve_order(harness_path):
  """Checks the SOLVE_STEPS order against _solve in harness.py.

  Args:
    harness_path: Path to harness.py.

  Returns:
    A list of problems (empty when the order matches).
  """
  text = pathlib.Path(harness_path).read_text(encoding="utf-8")
  start = text.find("async def _solve(")
  if start == -1:
    return ["harness.py has no _solve function"]
  end = text.find("\nasync def solve(", start)
  body = text[start:end if end != -1 else len(text)]
  positions = []
  for key, marker in SOLVE_MARKERS:
    match = re.search(marker, body, re.MULTILINE)
    positions.append(match.start() if match else None)
  problems = []
  for (key, marker), pos in zip(SOLVE_MARKERS, positions):
    if pos is None:
      problems.append(f"step {key}: marker {marker!r} not found in _solve's"
                      " top level")
  known = [(key, pos) for (key, _), pos in zip(SOLVE_MARKERS, positions)
           if pos is not None]
  for (key_a, pos_a), (key_b, pos_b) in zip(known, known[1:]):
    if pos_a >= pos_b:
      problems.append(f"step order broken: {key_a} does not precede {key_b}"
                      " in _solve")
  return problems


def fig1Architecture(out, harness=None):
  """Draws fig1_architecture.png: the _solve flow with step kinds.

  Args:
    out: Directory to write the PNG into.
    harness: Optional harness.py path to verify the step order first.

  Returns:
    The path of the written PNG.
  """
  if harness:
    problems = verify_solve_order(harness)
    if problems:
      for problem in problems:
        print(f"fig1: {problem}", file=sys.stderr)
      sys.exit("fig1: harness.py does not match the documented _solve order;"
               " update SOLVE_STEPS in scripts/make_figures.py")
  kinds = {"code": (CODE, "code"), "model": (MODEL, "model"),
           "model+code": (MODEL_CODE, "model + code"), "blind": (BLIND, "blind")}
  height = 0.52 * len(SOLVE_STEPS) + 1.2
  fig, ax = plt.subplots(figsize=(WIDTH_IN, height), dpi=DPI)
  ax.set_xlim(0, 1)
  ax.set_ylim(0, 1)
  ax.axis("off")
  box_h = 0.62 / len(SOLVE_STEPS)
  for index, (_, title, kind) in enumerate(SOLVE_STEPS):
    color, label = kinds[kind]
    y = 1.0 - (index + 1) * box_h - 0.06
    box = FancyBboxPatch((0.08, y), 0.84, box_h * 0.82,
                         boxstyle="round,pad=0.008", linewidth=1.2,
                         edgecolor=color, facecolor="white")
    ax.add_patch(box)
    ax.text(0.5, y + box_h * 0.41, title, ha="center", va="center",
            fontsize=9, color="black")
    ax.text(0.93, y + box_h * 0.41, label, ha="right", va="center",
            fontsize=7.5, color=color, style="italic")
    if index + 1 < len(SOLVE_STEPS):
      ax.annotate("", xy=(0.5, y - 0.06), xytext=(0.5, y),
                  arrowprops=dict(arrowstyle="-|>", color="black"))
  ax.set_title("harness.py _solve: code vs model steps (blind steps marked)",
               fontsize=11)
  path = out / "fig1_architecture.png"
  fig.savefig(path, dpi=DPI)
  plt.close(fig)
  return path


def read_csv_rows(path):
  """Reads the grade_snapshots.py CSV into per-task point lists.

  Args:
    path: The CSV file path.

  Returns:
    {task: [points]} where each point is {x-name: float or None, "score":
    float or None, "snapshot": str}; rows with a non-numeric score are kept
    with score None so missing data stays visible.
  """
  rows = {}
  if not path.is_file():
    return rows
  with open(path, newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle):
      task = (row.get("task") or "").strip()
      if not task:
        continue
      point = {"snapshot": row.get("snapshot") or ""}
      for name in ("minutes_since_start", "cumulative_calls", "cost_usd",
                   "score"):
        value = (row.get(name) or "").strip()
        try:
          point[name] = float(value)
        except ValueError:
          point[name] = None
      rows.setdefault(task, []).append(point)
  for points in rows.values():
    points.sort(key=lambda p: (p["minutes_since_start"] is None,
                               p["minutes_since_start"] or 0.0,
                               p["snapshot"]))
  return rows


def plateau_x(points, x_name):
  """Finds the plateau x of one task: the earliest x reaching its best score.

  Args:
    points: The task's point list from read_csv_rows.
    x_name: The budget axis column name.

  Returns:
    The x value at the plateau, or None when no point has both values.
  """
  best, plateau = None, None
  for point in points:
    score, x = point.get("score"), point.get(x_name)
    if score is None or x is None:
      continue
    if best is None or score > best:
      best, plateau = score, x
  return plateau


def fig2ScoreVsCost(out, csv_path, x_name="minutes_since_start"):
  """Draws fig2_score_vs_cost.png: one score line per task, plateau marked.

  Args:
    out: Directory to write the PNG into.
    csv_path: The CSV from scripts/grade_snapshots.py.
    x_name: The budget axis column (minutes_since_start, cumulative_calls or
      cost_usd).

  Returns:
    The path of the written PNG.
  """
  labels = {"minutes_since_start": "minutes since run start (min)",
            "cumulative_calls": "cumulative model calls (shared log, count)",
            "cost_usd": "task cost (USD)"}
  rows = read_csv_rows(csv_path)
  fig, ax = plt.subplots(figsize=(WIDTH_IN, 5.2), dpi=DPI)
  drawn = 0
  for index, (task, points) in enumerate(sorted(rows.items())):
    usable = sorted(
        (p for p in points if p.get(x_name) is not None
         and p.get("score") is not None),
        key=lambda p: p[x_name])
    if not usable:
      continue
    xs = [p[x_name] for p in usable]
    ys = [p["score"] for p in usable]
    color = PALETTE[index % len(PALETTE)]
    ax.plot(xs, ys, marker="o", markersize=4, linewidth=1.4, color=color)
    ax.annotate(task, xy=(xs[-1], ys[-1]), xytext=(5, 0),
                textcoords="offset points", fontsize=7, color=color,
                va="center")
    plateau = plateau_x(usable, x_name)
    if plateau is not None and len(xs) > 1:
      ax.axvline(plateau, color=color, linestyle=":", linewidth=1.0,
                 alpha=0.7)
      ax.annotate("plateau", xy=(plateau, max(ys)), xytext=(4, 6),
                  textcoords="offset points", fontsize=7, color=color)
    drawn += 1
  if not drawn:
    no_data(fig)
    ax.axis("off")
  else:
    ax.set_xlabel(labels[x_name])
    ax.set_ylabel("score (0-1)")
    ax.set_ylim(-0.02, 1.02)
    # Right margin for the direct task labels at each line's last point.
    right = ax.get_xlim()[1]
    ax.set_xlim(right=right + (right - ax.get_xlim()[0]) * 0.45)
    ax.set_title("score against budget per task (dotted line: plateau;"
                 " labels at line ends)", fontsize=11)
  path = out / "fig2_score_vs_cost.png"
  fig.savefig(path, dpi=DPI)
  plt.close(fig)
  return path


def load_dev_tasks(dev_set_path):
  """Reads all dev task ids from the kit's eval/dev_set.yaml.

  Args:
    dev_set_path: Path to dev_set.yaml.

  Returns:
    The list of task ids in file order, or [] when the file is missing.
  """
  if not dev_set_path.is_file():
    return []
  return [match.group(1) for line in dev_set_path.read_text(
      errors="replace").splitlines() if (match := DEV_ID_RE.match(line))]


def load_causes(path):
  """Reads the CENCOM-edited causes file into {task id: cause}.

  Args:
    path: The causes text file; one `task-id: cause` per line, `#` comments
      and blank lines ignored.

  Returns:
    The mapping; tasks not listed have no guessed cause.
  """
  causes = {}
  if not path.is_file():
    return causes
  for line in path.read_text(errors="replace").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or ":" not in line:
      continue
    task, cause = line.split(":", 1)
    causes[task.strip()] = cause.strip()
  return causes

def load_results(paths):
  """Merges results.json files into {task id: {measured, score}}.

  Args:
    paths: The results.json files, in order; later files override earlier
      ones per task.

  Returns:
    The mapping; a task counts as run when any row marks it measured or
    carries a numeric score.
  """
  out = {}
  for path in paths:
    if not path.is_file():
      continue
    try:
      data = json.loads(path.read_text(errors="replace"))
    except (OSError, ValueError):
      continue
    for row in data.get("tasks") or []:
      if not isinstance(row, dict) or not row.get("id"):
        continue
      score = row.get("score")
      measured = bool(row.get("measured")) or (
          isinstance(score, (int, float)) and not isinstance(score, bool))
      previous = out.get(row["id"], {})
      out[row["id"]] = {
          "measured": previous.get("measured", False) or measured,
          "score": score if isinstance(score, (int, float))
          and not isinstance(score, bool) else previous.get("score"),
      }
  return out


def group_tasks(tasks, causes, results):
  """Groups dev tasks by failure cause without guessing any cause.

  Args:
    tasks: All dev task ids.
    causes: {task id: cause} from the CENCOM-edited file.
    results: {task id: {measured, score}} from the results.json files.

  Returns:
    {cause: [task ids]}; tasks with results but no cause entry fall into
    "unclassified", tasks with no measured result into "not run".
  """
  groups = {}
  for task in tasks:
    if task in causes:
      groups.setdefault(causes[task], []).append(task)
    elif not results.get(task, {}).get("measured"):
      groups.setdefault("not run", []).append(task)
    else:
      groups.setdefault("unclassified", []).append(task)
  return groups


def fig3Failures(out, dev_set_path, results_paths, causes_path):
  """Draws fig3_failures.png: all dev tasks grouped by failure cause.

  Args:
    out: Directory to write the PNG into.
    dev_set_path: The kit's eval/dev_set.yaml (source of all task ids).
    results_paths: results.json files saying which tasks ran and their score.
    causes_path: The CENCOM-edited causes text file.

  Returns:
    The path of the written PNG.
  """
  tasks = load_dev_tasks(dev_set_path)
  causes = load_causes(causes_path)
  results = load_results(results_paths)
  groups = group_tasks(tasks, causes, results)
  if not tasks:
    fig, _ = plt.subplots(figsize=(WIDTH_IN, 3.0), dpi=DPI)
    no_data(fig, "no data: dev set not found")
    path = out / "fig3_failures.png"
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path
  order = sorted(g for g in groups if g not in ("not run", "unclassified"))
  order += [g for g in ("unclassified", "not run") if g in groups]
  color_of = {cause: PALETTE[index % len(PALETTE)]
              for index, cause in enumerate(order)}
  # Display rows top to bottom: a bold cause header, then its task rows.
  display = []  # ("cause", cause) or ("task", task, cause)
  for cause in order:
    display.append(("cause", cause))
    display.extend(("task", task, cause) for task in groups[cause])
  height = max(3.0, 0.26 * len(display) + 1.0)
  fig, ax = plt.subplots(figsize=(WIDTH_IN, height), dpi=DPI)
  tick_labels, tick_pos = [], []
  y = float(len(display))
  for entry in display:
    y -= 1.0
    if entry[0] == "cause":
      ax.text(0.0, y, f"{entry[1]} ({len(groups[entry[1]])} task(s))",
              fontsize=9, fontweight="bold", color=color_of[entry[1]],
              va="center")
      continue
    _, task, cause = entry
    tick_pos.append(y)
    tick_labels.append(task)
    result = results.get(task, {})
    score = result.get("score")
    if result.get("measured") and isinstance(score, (int, float)):
      ax.barh(y, score, height=0.7, color=color_of[cause], edgecolor="black",
              linewidth=0.4)
      ax.text(score + 0.02, y, f"{score:.2f}", va="center", fontsize=7)
    else:
      ax.text(0.02, y, "not run", va="center", fontsize=7, color=GREY,
              style="italic")
  ax.set_yticks(tick_pos)
  ax.set_yticklabels(tick_labels, fontsize=7)
  ax.set_ylim(0, len(display) + 0.5)
  ax.set_xlim(0, 1.15)
  ax.set_xlabel("score (0-1)")
  ax.set_title("dev-set tasks grouped by failure cause (causes: CENCOM file)",
               fontsize=11)
  fig.subplots_adjust(left=0.32, bottom=0.06, top=0.94)
  path = out / "fig3_failures.png"
  fig.savefig(path, dpi=DPI)
  plt.close(fig)
  return path


def main(argv=None):
  """Command-line entry point; returns the process exit status."""
  repo = pathlib.Path(__file__).resolve().parent.parent
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("--out", default="figures",
                      help="directory for the PNG files (default: figures/)")
  parser.add_argument("--csv", default=None,
                      help="the grade_snapshots.py CSV for fig2")
  parser.add_argument("--x", default="minutes_since_start",
                      choices=["minutes_since_start", "cumulative_calls",
                               "cost_usd"],
                      help="fig2 budget axis (default: minutes_since_start)")
  parser.add_argument("--results", nargs="*", default=[],
                      help="results.json files for fig3")
  parser.add_argument("--causes", default=None,
                      help="the CENCOM-edited causes file for fig3")
  parser.add_argument("--dev-set", default=str(repo.parent / "ple" / "eval"
                      "/dev_set.yaml"), help="the kit's eval/dev_set.yaml")
  parser.add_argument("--harness", default=str(repo / "harness.py"),
                      help="harness.py to verify the fig1 step order")
  args = parser.parse_args(argv)

  out = pathlib.Path(args.out)
  out.mkdir(parents=True, exist_ok=True)
  written = [fig1Architecture(out, harness=args.harness)]
  csv_path = pathlib.Path(args.csv) if args.csv else pathlib.Path("")
  written.append(fig2ScoreVsCost(out, csv_path, args.x))
  causes = pathlib.Path(args.causes) if args.causes else pathlib.Path("")
  written.append(fig3Failures(out, pathlib.Path(args.dev_set),
                              [pathlib.Path(p) for p in args.results], causes))
  for path in written:
    print(f"wrote {path}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
