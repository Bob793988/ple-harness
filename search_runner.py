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

"""Design-space search run by the harness, not by the agent (D10-A).

Standard library only; runs inside the task container. The agent supplies
  /tmp/ple/evaluate.py  evaluate(problem, x) -> {"feasible": bool,
                        "objective": float, "ratios": {limit name: demand/limit}}
  /tmp/ple/space.json   {"problems": [{"name", "goal": "max"|"min",
                        "variables": [{"name", "options": [...]} or
                                      {"name", "min", "max", "step"?}],
                        "current": {variable: value}}]}
and this script searches it: exhaustive when the grid is small, otherwise
random sampling followed by one local search per family of discrete choices.

  python3 search_runner.py list
  python3 search_runner.py run PROBLEM SECONDS
"""

import importlib.util
import json
import math
import multiprocessing
import os
import random
import re
import signal
import sys
import time

BASE = os.environ.get("PLE_DIR", "/tmp/ple")
FULL_GRID, SAMPLES, FAMILIES, STALL, GAIN = 20000, 2000, 10, 10, 0.001
EVAL_SEC = 20
_evaluate = None


def load():
  global _evaluate
  spec = importlib.util.spec_from_file_location("ple_evaluate", os.path.join(BASE, "evaluate.py"))
  module = importlib.util.module_from_spec(spec)
  sys.path.insert(0, BASE)
  spec.loader.exec_module(module)
  _evaluate = module.evaluate


def quiet():
  signal.signal(signal.SIGINT, signal.SIG_IGN)
  sys.stdout = open(os.devnull, "w")


def alarm(*_):
  raise TimeoutError("evaluation too slow")


def probe(job):
  """(feasible, objective, ratios, error) for one point, 20 s cap."""
  problem, goal, x = job
  signal.signal(signal.SIGALRM, alarm)
  signal.alarm(EVAL_SEC)
  try:
    r = _evaluate(problem, dict(x))
    value = float(r["objective"])
    ratios = {str(k): float(v) for k, v in (r.get("ratios") or {}).items()}
    if not math.isfinite(value) or any(math.isnan(v) for v in ratios.values()):
      return r.get("feasible"), None, {}, "non-finite result"
    return r.get("feasible"), value, ratios, None
  except Exception as exc:  # an unusable point, never a crash of the search
    return None, None, {}, f"{type(exc).__name__}: {exc}"[:160]
  finally:
    signal.alarm(0)


def call(job):
  """(x, rank, objective, failing limits, error); a lower rank is better."""
  problem, goal, x = job
  feasible, value, ratios, error = probe(job)
  if error or value is None:
    return x, None, None, [], error
  over = {k: v for k, v in ratios.items() if v > 1 + 1e-9}
  if feasible and not over:
    return x, (0, -value if goal == "max" else value), value, [], None
  excess = sum(min(v - 1, 1e6) for v in over.values()) if over else 1e6
  return x, (1, excess), value, sorted(over) or ["infeasible (no ratio over 1)"], None


def grid(v):
  if "options" in v:
    return list(v["options"])
  if v.get("step"):
    n = int(round((v["max"] - v["min"]) / v["step"] + 1e-9))
    return [round(v["min"] + i * v["step"], 10) for i in range(n + 1)]
  return None


def sample(variables, rng):
  return {v["name"]: rng.choice(g) if (g := grid(v)) else rng.uniform(v["min"], v["max"]) for v in variables}


def nudge(v, value, scale, rng):
  g = grid(v)
  if g:
    if not all(isinstance(o, (int, float)) for o in g):
      return rng.choice(g)
    i = min(range(len(g)), key=lambda k: abs(g[k] - value))
    reach = max(1, int(len(g) * scale))
    return g[max(0, min(len(g) - 1, i + rng.choice((-1, 1)) * rng.randint(1, reach)))]
  return max(v["min"], min(v["max"], value + rng.choice((-1, 1)) * rng.random() * scale * (v["max"] - v["min"])))


def check(p):
  if p.get("goal") not in ("max", "min") or not p.get("variables"):
    raise ValueError("a problem needs goal max|min and variables")
  for v in p["variables"]:
    if not v.get("options") and not ("min" in v and "max" in v and v["max"] >= v["min"]):
      raise ValueError(f"variable {v.get('name')} needs options, or min and max")


def spread(v):
  """Up to 5 values spread over the variable's range, ends included."""
  g = grid(v)
  if g:
    if len(g) <= 5:
      return g
    step = (len(g) - 1) / 4
    return list(dict.fromkeys(g[round(i * step)] for i in range(5)))
  lo, hi = v["min"], v["max"]
  return [lo + (hi - lo) * i / 4 for i in range(5)]


def inert(p, x, pool, seconds_left):
  """Names of the variables evaluate.py ignores (D12).

  From `x`, each variable alone takes up to 5 values spread over its
  range; a variable is inert when no probe moves the objective or any
  ratio beyond float noise. A failed probe is not evidence of inertia.

  Args:
    p: The problem dict.
    x: The base design, the best point or the delivered design.
    pool: A multiprocessing pool for the probes.
    seconds_left: Callable returning the seconds still allowed.

  Returns:
    The inert variable names, in the problem's order.
  """
  _, base_value, base_ratios, error = probe((p["name"], p["goal"], dict(x)))
  if error or base_value is None:
    return []
  dead = []
  for v in p["variables"]:
    if seconds_left() <= 10:
      break
    jobs = [
        (p["name"], p["goal"], {**x, v["name"]: o})
        for o in spread(v)
        if json.dumps({**x, v["name"]: o}, sort_keys=True) != json.dumps(x, sort_keys=True)
    ]
    if not jobs:
      continue
    moved = False
    for _, value, ratios, err in pool.map(probe, jobs, chunksize=1):
      if err or value is None:
        continue
      if abs(value - base_value) > 1e-9 * max(abs(value), abs(base_value), 1.0):
        moved = True
      for k, r in ratios.items():
        if abs(r - base_ratios.get(k, r)) > 1e-9 * max(abs(r), 1.0):
          moved = True
    if not moved:
      dead.append(v["name"])
  return dead


def run(p, seconds):
  check(p)
  start, rng = time.time(), random.Random(1)
  name, goal, variables = p["name"], p["goal"], p["variables"]
  slug = re.sub(r"[^A-Za-z0-9_-]", "_", str(name))
  out = os.path.join(BASE, f"best_{slug}.json")
  seen, scored, rejected, errors = set(), [], {}, {}
  values = []  # every objective a successful evaluation returned
  # the dead-variable sweep keeps a reserve, so a search that runs to the
  # last second cannot push it out of the harness's 295 s timeout
  reserve = min(45.0, seconds * 0.2)
  left = lambda: seconds - (time.time() - start) - reserve
  real_left = lambda: seconds - (time.time() - start)

  def note(result):
    x, rank, value, over, error = result
    if error is None and isinstance(value, (int, float)):
      values.append(float(value))
    for k in over:
      rejected[k] = rejected.get(k, 0) + 1
    if error:
      errors[error] = errors.get(error, 0) + 1
    if rank is not None:
      scored.append((rank, value, x, over))

  def batch(points, limit):
    """Evaluates new points in parallel until `limit` seconds are left."""
    jobs = []
    for x in points:
      k = json.dumps(x, sort_keys=True)
      if k not in seen:
        seen.add(k)
        jobs.append((name, goal, x))
    done = 0
    for i in range(0, len(jobs), width := 4 * workers):
      if left() <= limit:
        break
      for r in pool.map(call, jobs[i:i + width], chunksize=1):
        note(r)
        done += 1
    return done, done == len(jobs)

  starts = [p["current"]] if p.get("current") else []
  try:
    starts.append(json.load(open(out, encoding="utf-8"))["x"])
  except Exception:
    pass
  names = {v["name"] for v in variables}
  starts = [x for x in starts if isinstance(x, dict) and set(x) == names]
  workers = max(1, min(4, os.cpu_count() or 1))
  sizes = [len(g) if (g := grid(v)) else None for v in variables]
  small = all(sizes) and math.prod(sizes) <= FULL_GRID
  with multiprocessing.Pool(workers, initializer=quiet) as pool:
    total, _ = batch(starts, 0)
    current = scored[0] if p.get("current") in starts and scored else None
    complete, mode = False, "exhaustive" if small else "sampled"
    if small:
      points = [{}]
      for v in variables:
        points = [{**x, v["name"]: o} for x in points for o in grid(v)]
      rng.shuffle(points)
      n, complete = batch(points, 0)
      total += n
    if not complete:
      if not small:
        total += batch([sample(variables, rng) for _ in range(SAMPLES)], seconds * 0.5)[0]
      # one local search per family of discrete choices, so that a family whose
      # first samples look poor still gets refined
      fixed = [v["name"] for v in variables if (g := grid(v)) and (len(g) <= 12 or not isinstance(g[0], (int, float)))]
      free = [v for v in variables if v["name"] not in fixed]
      family = lambda x: json.dumps([x[k] for k in fixed])
      best = {}
      for s in sorted(scored, key=lambda s: s[0]):
        best.setdefault(family(s[2]), s)
      ranked = list(best)
      ok = [k for k in ranked if best[k][0][0] == 0][:FAMILIES]
      active = {k: [0.25, 0] for k in ok + [k for k in ranked if k not in ok][:FAMILIES]}
      while active and free and left() > 0:
        for k in sorted(active, key=lambda k: best[k][0]):
          scale, stall = active[k]
          rank, _, x = best[k][:3]
          moves = [{**x, v["name"]: nudge(v, x[v["name"]], scale, rng)} for v in free]
          for _ in range(3 * len(free)):  # several at once, along a binding limit
            y = dict(x)
            for v in rng.sample(free, min(len(free), rng.randint(2, 3))):
              y[v["name"]] = nudge(v, y[v["name"]], scale, rng)
            moves.append(y)
          mark = len(scored)
          n, _ = batch(moves, 0)
          total += n
          top = min(scored[mark:], key=lambda s: s[0], default=None)
          gain = rank[1] - top[0][1] if top and top[0] < rank else 0
          if top and top[0] < rank:
            best[k] = top
          if top and top[0][0] < rank[0] or gain > GAIN / 10 * max(abs(rank[1]), 1e-9):
            active[k] = [scale, 0]
          elif stall + 1 >= STALL:
            del active[k]
          else:
            active[k] = [max(scale * 0.6, 0.001), stall + 1]
          if left() <= 0:
            break
      complete = not active or not free
    # dead-variable sweep (D12): from the best point (or the delivered
    # design), vary each variable alone over up to 5 values; one that
    # moves neither the objective nor any ratio is inert
    base = min(scored, key=lambda s: s[0])[2] if scored else (starts[0] if starts else None)
    dead = []
    if base is not None and real_left() > 10:
      try:
        dead = inert(p, base, pool, real_left)
      except Exception:
        dead = []
  scored.sort(key=lambda s: s[0])
  result = {"problem": name, "goal": goal, "mode": mode, "complete": complete, "evaluations": total,
            "feasible": bool(scored) and scored[0][0][0] == 0,
            "x": scored[0][2] if scored else None, "objective": scored[0][1] if scored else None,
            "current_feasible": current is not None and current[0][0] == 0,
            "current_objective": current[1] if current else None,
            "current_failing": current[3] if current else [],
            "objective_min": min(values) if values else None,
            "objective_max": max(values) if values else None,
            "distinct_objectives": len(set(values)),
            "inert": dead,
            "rejected_by": dict(sorted(rejected.items(), key=lambda k: -k[1])[:8]),
            "errors": dict(sorted(errors.items(), key=lambda k: -k[1])[:4])}
  with open(out, "w", encoding="utf-8") as f:
    json.dump(result, f, indent=1)
  return result


def value(p):
  """The evaluator's objective for the problem's current design (D12).

  Evaluates only the "current" design, so the harness can anchor a fresh
  number after run_gate changed the design and space.json following the
  last sweep.

  Args:
    p: The problem dict.

  Returns:
    {"problem", "feasible", "objective", "failing"} for the current design.

  Raises:
    ValueError: The problem has no current design or the evaluation fails.
  """
  check(p)
  current = p.get("current")
  if not isinstance(current, dict) or not current:
    raise ValueError(f"problem {p.get('name')} has no current design")
  feasible, val, ratios, error = probe((p["name"], p["goal"], dict(current)))
  if error or val is None:
    raise ValueError(error or "no objective")
  over = sorted(k for k, v in ratios.items() if v > 1 + 1e-9)
  failing = over or ([] if feasible else ["infeasible (no ratio over 1)"])
  return {"problem": p["name"], "feasible": bool(feasible) and not over,
          "objective": val, "failing": failing}


def main():
  try:
    problems = json.load(open(os.path.join(BASE, "space.json"), encoding="utf-8"))["problems"]
    if sys.argv[1] == "list":
      for p in problems:
        check(p)
      print("SEARCH_PROBLEMS=" + json.dumps([p["name"] for p in problems]))
      return
    load()
    p = next(p for p in problems if str(p["name"]) == sys.argv[2])
    if sys.argv[1] == "value":
      print("SEARCH_VALUE=" + json.dumps(value(p)))
      return
    print("SEARCH_RESULT=" + json.dumps(run(p, float(sys.argv[3]))))
  except Exception as exc:
    print("SEARCH_ERROR=" + f"{type(exc).__name__}: {exc}"[:400])
    sys.exit(1)


if __name__ == "__main__":
  main()
