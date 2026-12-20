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

"""Builds `dev-results/task_inventory.md`, one row per public dev task.

Run on the machine that holds the task cache (it fills the world-image, CPU
and memory columns from each task's `task.toml`; outside it they stay `?`):

    uv run --with pyyaml python scripts/task_inventory.py ~/ple

Positional argument: the local checkout of google-research/ple (provides
`eval/dev_set.yaml`). Task folders are looked up under
`~/.cache/plebench/tasks/<revision>/tasks/<id>/task.toml`.
"""

import json
import pathlib
import sys
import tomllib

import yaml

DEV_SET = pathlib.Path("eval/dev_set.yaml")
OUT = pathlib.Path("dev-results/task_inventory.md")
RESULTS_GLOB = "dev-results/*.json"


def main() -> int:
  ple = pathlib.Path(sys.argv[1]).expanduser().resolve()
  dev = yaml.safe_load((ple / DEV_SET).read_text())
  revision = dev["tasks_revision"]

  # Latest measurement per task, across every saved run.
  runs = []
  for path in sorted(pathlib.Path(".").glob(RESULTS_GLOB)):
    try:
      runs.append((path.name, json.loads(path.read_text())))
    except (json.JSONDecodeError, OSError):
      continue
  runs.sort(key=lambda item: item[1].get("date", ""))
  latest = {}
  for name, run in runs:
    for task in run.get("tasks", []):
      tid = task.get("id")
      if task.get("measured") and tid:
        latest[tid] = {
            "score": task.get("score"),
            "run": name,
            "judge": run.get("judge_model", ""),
        }

  cache = pathlib.Path.home() / ".cache/plebench" / "tasks"
  rows, world_count, never_run = [], 0, []
  for task in dev["tasks"]:
    tid = task["id"]
    # the local cache may hold any revision; prefer the one dev_set.yaml names,
    # else take the newest folder that has this task
    toml_path = None
    for tasks_dir in [cache / revision / "tasks", *sorted(
        cache.glob("*/tasks"), key=lambda p: p.stat().st_mtime, reverse=True
    )]:
      candidate = tasks_dir / tid / "task.toml"
      if candidate.exists():
        toml_path = candidate
        break
    world, cpus, mem = "?", "?", "?"
    if toml_path.exists():
      data = tomllib.loads(toml_path.read_text())
      has_mcp = bool(data.get("mcp_servers"))
      world = "yes" if has_mcp else "no"
      world_count += has_mcp
      cpus = data.get("cpus", "?")
      mem = data.get("memory_mb", "?")
    score = latest.get(tid)
    if score:
      last = f"{score['score']:.3f} ({score['run']})"
      judge = score["judge"] or "?"
      status = "measured"
    else:
      last, judge, status = "-", "-", "never run"
      never_run.append(tid)
    rows.append(
        f"| {tid} | {task.get('domain', '?')} | {task.get('grading', '?')}"
        f" | {world} | {cpus} | {mem} | {last} | {judge} | {status} |"
    )

  lightest = sorted(
      (t for t in dev["tasks"] if latest.get(t["id"])),
      key=lambda t: t.get("time_limit_min", 999),
  )[:3]
  lines = [
      "# Dev task inventory",
      "",
      "One row per public dev task. `world`/`cpus`/`memory_mb` come from each",
      "task's `task.toml`; they read `?` when this file was generated without",
      "the task cache (rerun `scripts/task_inventory.py` on the Mac to fill",
      "them). `last score` is the latest measured run in `dev-results/`.",
      "",
      "| id | domain | grading | world | cpus | memory_mb | last score |"
      " judge used | status |",
      "|---|---|---|---|---|---|---|---|---|",
      *rows,
      "",
      "## Summary",
      "",
      f"- Tasks needing a world image (MCP servers): {world_count} of"
      f" {len(dev['tasks'])} known from the cache"
      + ("; rerun on the Mac for the exact count" if world_count == 0 else "")
      + ".",
      "- Lightest pilot candidates (already measured, shortest time limit):"
      f" {', '.join(t['id'] for t in lightest) or '(none measured)'};"
      " footing-settlement-verification is the one whose image is already",
      "  built.",
      f"- Never run ({len(never_run)}): {', '.join(never_run) or 'none'}.",
      "",
  ]
  OUT.write_text("\n".join(lines))
  print(f"wrote {OUT}: {len(rows)} tasks, {len(never_run)} never run")
  return 0


if __name__ == "__main__":
  sys.exit(main())
