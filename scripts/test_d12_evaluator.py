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

"""Regression checks for D12: catching a wrong evaluator.

1. Dead variables: search_runner.py, run for real on files in a temp
   PLE_DIR, lists the variables evaluate.py ignores as `inert` (an
   evaluator that reads 4 of 5 variables -> the fifth is inert; a correct
   one -> none), and `value` evaluates only the "current" design and
   prints its SEARCH_VALUE. The harness names inert variables in the fix
   message, logs inert=N, and a sweep with inert variables is not done -
   while the 2-message limit still applies,
2. blind objective check: the harness anchors "OBJ1"/"OBJ2"/"OBJ3" per
   problem in space.json (at most 3, short ids so identical designs
   cannot collide and models cannot misquote a JSON blob), the blind
   prompt carries the design values and the goal but never the objective
   value, an unanswered asked id is logged, a 2.4x-wrong objective is one
   conflict through the arbiter path on the right problem, a correct one
   is no message, the anchor value comes from a fresh `value` call (not
   the last sweep, which a later run_gate can stale out), and after the
   fix the search runs once more (outside the sweep limit) before the
   gate re-runs,
3. current_register follows the latest clause scan, so the register copy
   reads the repackaged deliverable, not the first scan's path.

Each case fails on main and passes after the fix. The runner cases are
real subprocess calls over real files; the harness cases use fake
sessions and a stubbed agent loop.
"""

import asyncio
import importlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import types

os.environ.setdefault("MODEL_NAME", "test-model")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class _FakeClient:
  def __init__(self, **kwargs):
    pass


sys.modules.setdefault(
    "openai",
    types.SimpleNamespace(
        AsyncOpenAI=_FakeClient,
        APIError=type("APIError", (Exception,), {}),
    ),
)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


LEDGER_OK = json.dumps(
    [{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True}]
)
REGISTER_ROWS = (
    "document,clause,requirement,value\nspec.md,2.1,wind speed,40\n"
)
SEARCH_TASK = "Deliver the least-cost life-cycle design as `design.pdf`."
REGISTER_TASK = (
    "Deliver the least-cost life-cycle design and a requirements register"
    " as `register.csv`."
)
BLIND_MARK = "re-deriving analysis quantities"
ARBITER_MARK = "arbitrate a disagreement"
VERIFIER_MARK = "audit whether"
MERGE_MARK = "Keep every existing correct row"
DECIDER_MARK = "You decide which clauses"


def clause_out(rows, missing, uncovered=(), register="./register.csv"):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": register, "rows": rows, "clauses": 109,
      "missing": missing, "uncited_docs": []}), "UNCOVERED"]
  lines += [f"- {u}" for u in uncovered]
  lines.append("STATUS_STATEMENTS")
  return "\n".join(lines)


def search_result(name="p1", goal="min", evals=2426, feasible=True,
                  objective=240.0, current_objective=240.0, x=None,
                  inert=(), distinct=132):
  return "SEARCH_RESULT=" + json.dumps({
      "problem": name, "goal": goal, "mode": "sampled", "complete": True,
      "evaluations": evals, "feasible": feasible, "x": x or {"a": 1},
      "objective": objective, "current_feasible": True,
      "current_objective": current_objective,
      "distinct_objectives": distinct, "rejected_by": {}, "errors": {},
      "inert": list(inert)})


LIST1 = 'SEARCH_PROBLEMS=["p1"]'
LIST4 = 'SEARCH_PROBLEMS=["p1", "p2", "p3", "p4"]'

SPACE1 = {"problems": [{
    "name": "p1", "goal": "min", "units": "USD",
    "variables": [{"name": "a", "options": [1, 2, 3]}],
    "current": {"a": 1}}]}

SPACE4 = {"problems": [
    {"name": f"p{i}", "goal": "min", "units": "USD",
     "variables": [{"name": "a", "options": [1, 2, 3]}],
     "current": {"a": i}} for i in range(1, 5)
]}

DECIDER_ROW = json.dumps(
    [{"n": 1, "verdict": "row", "requirement": "wind speed", "value": "40",
      "units": "m/s", "items": "tower"}]
)
UNCOVERED = [{"document": "spec.md", "clause": "2.1",
              "text": "The design wind speed shall not exceed 40 m/s."}]

SPACE5 = {"problems": [{
    "name": "p1", "goal": "min",
    "variables": [
        {"name": "x1", "min": 1, "max": 3}, {"name": "x2", "min": 1, "max": 3},
        {"name": "x3", "options": [1, 2, 3]}, {"name": "x4", "min": 1, "max": 3},
        {"name": "x5", "options": ["a", "b", "c"]}],
    "current": {"x1": 2, "x2": 2, "x3": 2, "x4": 2, "x5": "a"}}]}

EVAL_IGNORES_TWO = (
    "def evaluate(problem, x):\n"
    "    return {\"feasible\": True,\n"
    "            \"objective\": x[\"x1\"] + x[\"x2\"] + x[\"x3\"],\n"
    "            \"ratios\": {\"r1\": x[\"x1\"] / 4}}\n"
)
EVAL_CORRECT = (
    "def evaluate(problem, x):\n"
    "    m = {\"a\": 1.0, \"b\": 2.0, \"c\": 3.0}\n"
    "    return {\"feasible\": True,\n"
    "            \"objective\": x[\"x1\"] + x[\"x2\"] + x[\"x3\"]"
    " + x[\"x4\"] + m[x[\"x5\"]],\n"
    "            \"ratios\": {\"r1\": x[\"x4\"] / 4}}\n"
)


EVAL_OVER = (
    "def evaluate(problem, x):\n"
    "    return {\"feasible\": True,\n"
    "            \"objective\": x[\"x1\"],\n"
    "            \"ratios\": {\"r1\": 1.5}}\n"
)


class Canned:
  """Sequential canned outputs; the last one repeats."""

  def __init__(self, outputs):
    self.outputs = list(outputs)
    self.i = 0

  def next(self):
    value = self.outputs[min(self.i, len(self.outputs) - 1)]
    self.i += 1
    return value


class Session:
  """Fake `taskbridge.Session` with canned runner and clause outputs."""

  def __init__(self, instruction=SEARCH_TASK, space=SPACE1,
               list_outputs=(LIST1,), run_outputs=(), clause_outputs=(),
               uncovered=None, value_objectives=None):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.space = space
    self.list_outputs = Canned(list(list_outputs))
    self.run_outputs = Canned(list(run_outputs) or [search_result()])
    self.clause_outputs = Canned(list(clause_outputs))
    self.uncovered = uncovered
    self.value_objectives = dict(value_objectives or {})
    self.list_execs = 0
    self.run_execs = 0
    self.value_execs = 0
    self.exec_commands = []
    self.copied = []
    self.written = {}
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *args):
    pass

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    if "check_ledger.py" in command:
      return {"exit_code": 0, "output": LEDGER_OK}
    if "PLEDOCS" in command:
      return {"exit_code": 0, "output": "GOVERNING_DOCS\nDO_NOT_CITE"}
    if "PLECLAUSE" in command:
      return {"exit_code": 0, "output": self.clause_outputs.next()}
    if "PLECOPY" in command:
      argv = shlex.split(command.split("<<")[0])
      src, base = argv[-2], argv[-1]
      self.copied.append((src, base))
      member = src.partition("!")[2] or src
      return {"exit_code": 0, "output": "REGISTER_COPY=" + base + "."
              + member.rsplit(".", 1)[-1].lower()}
    if "search_runner.py list" in command:
      self.list_execs += 1
      return {"exit_code": 1, "output": self.list_outputs.next()}
    if "search_runner.py value" in command:
      self.value_execs += 1
      argv = shlex.split(command)
      name = argv[-1]
      value = self.value_objectives.get(name)
      if value is None:
        return {"exit_code": 1, "output": "SEARCH_ERROR=ValueError: broken"}
      return {"exit_code": 0, "output": "SEARCH_VALUE=" + json.dumps(
          {"problem": name, "feasible": True, "objective": value,
           "failing": []})}
    if "search_runner.py run" in command:
      self.run_execs += 1
      return {"exit_code": 0, "output": self.run_outputs.next()}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("space.json"):
      if self.space is None:
        raise RuntimeError("missing file")
      return json.dumps(self.space).encode()
    if path.endswith("uncovered.json"):
      if self.uncovered is None:
        raise RuntimeError("missing file")
      return json.dumps(self.uncovered).encode()
    if path.endswith("ledger.json"):
      return LEDGER_OK.encode()
    if "register_example" in path or "register_good" in path:
      return REGISTER_ROWS.encode()
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class Stub:
  """Fake `agent`: replies per conversation kind, records everything."""

  def __init__(self, blind_values=None, decider_reply=DECIDER_ROW,
               drop_ids=()):
    self.blind_values = dict(blind_values or {})
    self.decider_reply = decider_reply
    self.drop_ids = set(drop_ids)
    self.calls = []
    self.blind_prompts = []
    self.arbiter_prompts = []

  async def __call__(self, session, messages, tools, until, final=False,
                     budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    system, last_user = texts[0], texts[-1]
    if BLIND_MARK in system:
      self.blind_prompts.append(last_user)
      start, end = last_user.find("["), last_user.rfind("]")
      ask = json.loads(last_user[start : end + 1])
      out = []
      for entry in ask:
        if not isinstance(entry, dict) or "design" not in entry:
          continue
        if entry.get("id") in self.drop_ids:
          continue
        problem = str(entry.get("name", "")).rsplit(": ", 1)[-1]
        value = self.blind_values.get(problem, 1.0)
        out.append({
            "id": entry["id"], "value": value, "units": "",
            "method": "independent sum",
            "basis": [{"factor": 1.0, "clause": "spec.md 2.1"}]})
        out.append({
            "id": entry["id"] + " | material", "value": value / 2,
            "units": "", "method": "material share",
            "basis": [{"factor": 0.5, "clause": "spec.md 2.2"}]})
      return json.dumps(out)
    if ARBITER_MARK in system:
      self.arbiter_prompts.append(last_user)
      return (
          "The engineer's objective double-counts the material cost,"
          " per spec.md 2.1."
      )
    if DECIDER_MARK in system:
      return self.decider_reply
    if VERIFIER_MARK in system:
      return "PASS"
    if MERGE_MARK in " ".join(texts):
      return "merged"
    return "summary"

  def user_texts(self):
    seen, out = set(), []
    for call in self.calls:
      for message in call:
        if message.get("role") == "user":
          marker = id(message)
          if marker not in seen:
            seen.add(marker)
            out.append(str(message.get("content", "")))
    return out


ENV = {"LEDGER": "1", "REGISTER": "1", "CLAUSES": "1", "SEARCH": "1",
       "ANCHORS": "1", "MARGIN": "0.85", "EFFORT_FALLBACK": "1"}


def run_case(session, stub, **env):
  saved = {key: os.environ.get(key) for key in ENV}
  os.environ.update({key: str(value) for key, value in ENV.items()})
  os.environ.update({key: str(value) for key, value in env.items()})
  try:
    import harness  # noqa: PLC0415
    importlib.reload(harness)
    harness.agent = stub
    return asyncio.run(harness.solve(session))
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def run_runner(base, evaluate_text, seconds="15"):
  base = pathlib.Path(base)
  (base / "space.json").write_text(json.dumps(SPACE5), encoding="utf-8")
  (base / "evaluate.py").write_text(evaluate_text, encoding="utf-8")
  proc = subprocess.run(
      [sys.executable, str(ROOT / "search_runner.py"), "run", "p1", seconds],
      capture_output=True, text=True,
      env={**os.environ, "PLE_DIR": str(base)}, timeout=120,
  )
  mark = proc.stdout.rfind("SEARCH_RESULT=")
  assert mark != -1, f"the runner failed: {proc.stdout} {proc.stderr}"
  return json.loads(
      proc.stdout[mark + len("SEARCH_RESULT=") :].splitlines()[0]
  )


def run_value(base, evaluate_text):
  base = pathlib.Path(base)
  (base / "space.json").write_text(json.dumps(SPACE5), encoding="utf-8")
  (base / "evaluate.py").write_text(evaluate_text, encoding="utf-8")
  proc = subprocess.run(
      [sys.executable, str(ROOT / "search_runner.py"), "value", "p1"],
      capture_output=True, text=True,
      env={**os.environ, "PLE_DIR": str(base)}, timeout=60,
  )
  mark = proc.stdout.rfind("SEARCH_VALUE=")
  if mark == -1:
    return None
  return json.loads(
      proc.stdout[mark + len("SEARCH_VALUE=") :].splitlines()[0]
  )


def case_1():
  """Fix 1: the runner lists inert variables and evaluates `value`."""
  base = pathlib.Path(tempfile.mkdtemp(prefix="ple_d12_"))
  try:
    result = run_runner(base, EVAL_IGNORES_TWO)
    check("1: the ignored variables are listed as inert",
          sorted(result.get("inert") or []) == ["x4", "x5"])
    result = run_runner(base, EVAL_CORRECT)
    check("1: a correct evaluator has no inert variables",
          result.get("inert") == [])
    value = run_value(base, EVAL_CORRECT)
    check("1: value mode evaluates only the current design",
          value is not None and value["problem"] == "p1"
          and value["objective"] == 9.0 and value["feasible"] is True
          and value["failing"] == [])
    value = run_value(base, EVAL_OVER)
    check("1: value mode reports the failing limits",
          value is not None and value["feasible"] is False
          and value["failing"] == ["r1"])
  finally:
    shutil.rmtree(base, ignore_errors=True)


def case_2():
  """Fix 2 and 3: a 2.4x-wrong objective is one conflict and a re-search."""
  session = Session(
      list_outputs=(LIST1,),
      run_outputs=[
          search_result(objective=240.0, current_objective=240.0),
          search_result(objective=100.0, current_objective=100.0),
      ],
      value_objectives={"p1": 240.0})
  stub = Stub(blind_values={"p1": 100.0})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2: the blind prompt exists", len(stub.blind_prompts) == 1)
  check("2: the blind prompt never shows the objective value",
        stub.blind_prompts and "240" not in stub.blind_prompts[0])
  check("2: the blind prompt carries the design and the goal",
        stub.blind_prompts and '"design"' in stub.blind_prompts[0]
        and '"goal"' in stub.blind_prompts[0])
  check("2: the anchor value comes from a fresh value call",
        session.value_execs == 1)
  check("2: one objective anchor is one conflict", any(
      "anchors: n=1 conflicts=1 obj=1" in line for line in session.logs))
  check("2: the arbiter sees both values and the component",
        len(stub.arbiter_prompts) == 1
        and "240" in stub.arbiter_prompts[0]
        and "100" in stub.arbiter_prompts[0]
        and "| material" in stub.arbiter_prompts[0])
  check("2: the verdict is sent to the worker", any(
      "A blind re-derivation" in text for text in stub.user_texts()))
  check("2: the search runs once more after the fix",
        session.run_execs == 2 and any(
            "search: round=2 problem=p1" in line for line in session.logs))
  check("2: the gate re-runs after the extra sweep", any(
      "gate: round=2" in line for line in session.logs))

  session = Session(
      list_outputs=(LIST1,),
      run_outputs=[search_result(objective=240.0, current_objective=240.0)],
      value_objectives={"p1": 240.0})
  stub = Stub(blind_values={"p1": 240.0})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2b: a correct objective is no conflict", any(
      "anchors: n=1 conflicts=0 obj=1" in line for line in session.logs))
  check("2b: no arbiter and no re-search",
        not stub.arbiter_prompts and session.run_execs == 1)
  check("2b: no message", not any(
      "A blind re-derivation" in text for text in stub.user_texts()))

  session = Session(
      space=SPACE4, list_outputs=(LIST4,),
      run_outputs=[
          search_result(name=f"p{i}", objective=100.0 * i,
                        current_objective=100.0 * i) for i in range(1, 5)
      ],
      value_objectives={"p1": 100.0, "p2": 200.0, "p3": 300.0, "p4": 400.0})
  stub = Stub(blind_values={"p1": 100.0, "p2": 200.0, "p3": 300.0})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2c: at most 3 problems get an objective anchor", any(
      "anchors: n=3 conflicts=0 obj=3" in line for line in session.logs))
  check("2c: the blind prompt has 3 design entries",
        stub.blind_prompts and stub.blind_prompts[0].count('"design"') == 3)

  identical = {"problems": [
      {"name": "p1", "goal": "min", "units": "USD",
       "variables": [{"name": "a", "options": [1, 2, 3]}],
       "current": {"a": 1}},
      {"name": "p2", "goal": "min", "units": "USD",
       "variables": [{"name": "a", "options": [1, 2, 3]}],
       "current": {"a": 1}},
  ]}
  session = Session(
      space=identical, list_outputs=('SEARCH_PROBLEMS=["p1", "p2"]',),
      run_outputs=[
          search_result(name="p1", objective=100.0, current_objective=100.0),
          search_result(name="p2", objective=240.0, current_objective=240.0),
      ],
      value_objectives={"p1": 100.0, "p2": 240.0})
  stub = Stub(blind_values={"p1": 100.0, "p2": 100.0})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2d: identical designs get distinct short ids", any(
      "anchors: n=2 conflicts=1 obj=2" in line for line in session.logs))
  check("2d: the blind prompt asks OBJ1 and OBJ2",
        stub.blind_prompts and '"OBJ1"' in stub.blind_prompts[0]
        and '"OBJ2"' in stub.blind_prompts[0])
  check("2d: the conflict is on the 2.4x-wrong problem",
        len(stub.arbiter_prompts) == 1
        and ": p2" in stub.arbiter_prompts[0]
        and "240" in stub.arbiter_prompts[0]
        and ": p1" not in stub.arbiter_prompts[0])

  session = Session(
      list_outputs=(LIST1,),
      run_outputs=[search_result(objective=240.0, current_objective=240.0)],
      value_objectives={"p1": 100.0})
  stub = Stub(blind_values={"p1": 100.0})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2e: the anchor carries the fresh value, not the stale sweep's",
        any("anchors: n=1 conflicts=0 obj=1" in line
            for line in session.logs))
  check("2e: no arbiter and no re-search on the fresh value",
        not stub.arbiter_prompts and session.run_execs == 1)

  session = Session(
      list_outputs=(LIST1,),
      run_outputs=[search_result(objective=240.0, current_objective=240.0)],
      value_objectives={})
  stub = Stub()
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2f: a failed value call skips the anchor and is logged",
        not stub.blind_prompts and any(
            "anchors: value failed: p1" in line for line in session.logs))

  session = Session(
      list_outputs=(LIST1,),
      run_outputs=[search_result(objective=240.0, current_objective=240.0)],
      value_objectives={"p1": 240.0})
  stub = Stub(blind_values={"p1": 240.0}, drop_ids={"OBJ1"})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  check("2g: an unanswered asked id is counted and logged", any(
      "unanswered=1" in line for line in session.logs))


def case_3():
  """Fix 1 in the harness: inert variables name the fix, limit holds."""
  session = Session(
      list_outputs=(LIST1,),
      run_outputs=[search_result(
          objective=240.0, current_objective=240.0, inert=["x4", "x5"])])
  stub = Stub(blind_values={"p1": 240.0})
  run_case(session, stub, CLAUSES="0", REGISTER="0")
  texts = [
      text for text in stub.user_texts()
      if "These variables have no effect" in text
  ]
  check("3: the fix message names the inert variables", any(
      "These variables have no effect in evaluate.py: x4, x5. In reality"
      " each one changes a cost, a capacity or a limit. Model them, or"
      " remove them and say why." in text for text in texts))
  check("3: the log carries inert=N", any(
      "inert=2" in line for line in session.logs))
  check("3: the message limit still applies", len(texts) == 2)


def case_4():
  """Fix 4: the register copy follows the latest scan's path."""
  session = Session(
      instruction=REGISTER_TASK, space=None,
      clause_outputs=[
          clause_out(51, 3, ["spec.md | 2.1 | wind speed"],
                     register="./register_a.csv"),
          clause_out(51, 0, register="./register_b.csv"),
      ],
      uncovered=UNCOVERED)
  stub = Stub()
  run_case(session, stub, SEARCH="0", ANCHORS="0")
  good = [src for src, base in session.copied if "register_good" in base]
  check("4: the register copy reads the repackaged register",
        good and good[-1] == "./register_b.csv")
  check("4: the save is logged", any(
      "clauses: saved rows=51 missing=0" in line for line in session.logs))


def main():
  case_1()
  case_2()
  case_3()
  case_4()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS" if ok else "FAIL") + f": {name}")
  total, passed = len(RESULTS), len(RESULTS) - len(failed)
  print(f"\nD12 evaluator checks: {passed}/{total} passed")
  return 0 if not failed else 1


if __name__ == "__main__":
  sys.exit(main())
