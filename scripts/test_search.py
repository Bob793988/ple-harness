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

"""Unit-style checks for the D10-A harness-run design-space search.

Harness cases run harness.solve() with fake sessions (canned runner outputs):
no keyword -> nothing runs; keyword without space.json -> one request;
NO_OBJECTIVE accepted; gap -> message contains the best x, then re-search;
infeasible -> message contains the rejected_by counts; runner error -> one
repair message; at most 3 sweeps and 2 messages; SEARCH=0 -> unchanged.
Direct cases run search_runner.py itself in a temp PLE_DIR: exhaustive,
sampled with a coupled limit, crashing evaluator.

harness.py is reloaded per case because SEARCH is read at import time.
"""

import asyncio
import importlib
import json
import os
import pathlib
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
    "openai", types.SimpleNamespace(AsyncOpenAI=_FakeClient)
)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


LEDGER_OK = json.dumps(
    [{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True}]
)
PLAIN_TASK = "Deliver a feasibility study as `summary.pdf`."
SEARCH_TASK = "Deliver the least-cost design as `summary.pdf`."
ASK_MARKER = "the two files it needs are missing"
MESSAGE_MARKER = "The design-space search found gaps"


def search_result(name="p1", goal="max", mode="exhaustive", evals=42,
                  feasible=True, objective=0.99, current_feasible=True,
                  current_objective=0.8, x=None, rejected=None, errors=None):
  return "SEARCH_RESULT=" + json.dumps({
      "problem": name, "goal": goal, "mode": mode, "complete": True,
      "evaluations": evals, "feasible": feasible, "x": x or {"a": 3},
      "objective": objective, "current_feasible": current_feasible,
      "current_objective": current_objective,
      "rejected_by": rejected or {}, "errors": errors or {}})


LIST_OK = 'SEARCH_PROBLEMS=["p1", "p 2"]'
LIST_ERROR = "SEARCH_ERROR=ValueError: a problem needs goal max|min"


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
  """Fake `taskbridge.Session` with canned search-runner outputs."""

  def __init__(self, instruction, space=None, list_outputs=(LIST_OK,),
               run_outputs=(), ask_reply="summary"):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.space = space
    self._list = Canned(list(list_outputs))
    self._run = Canned(list(run_outputs) or [search_result()])
    self.ask_reply = ask_reply
    self.list_execs = 0
    self.run_execs = 0
    self.exec_commands = []
    self.exec_timeouts = []
    self.written = {}
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    self.exec_timeouts.append(timeout_sec)
    if "check_ledger.py" in command:
      return {"exit_code": 0, "output": LEDGER_OK}
    if "search_runner.py list" in command:
      self.list_execs += 1
      return {"exit_code": 1, "output": self._list.next()}
    if "search_runner.py run" in command:
      self.run_execs += 1
      return {"exit_code": 0, "output": self._run.next()}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("space.json"):
      if self.space is None:
        raise RuntimeError("missing file")
      return json.dumps(self.space).encode()
    if path.endswith("ledger.json"):
      return LEDGER_OK.encode()
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class AgentStub:
  """Fake `agent`: canned replies per conversation kind, records calls."""

  def __init__(self, ask_reply="summary"):
    self.ask_reply = ask_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False, budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    if any(ASK_MARKER in t for t in texts):
      return self.ask_reply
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


def run_case(instruction, space=None, list_outputs=(LIST_OK,),
             run_outputs=(), ask_reply="summary", **env):
  saved = os.environ.get("SEARCH")
  os.environ["LEDGER"] = "1"
  os.environ["REGISTER"] = "1"
  os.environ.update({key: str(value) for key, value in env.items()})
  try:
    import harness  # noqa: PLC0415
    importlib.reload(harness)
    stub = AgentStub(ask_reply=ask_reply)
    harness.agent = stub
    session = Session(
        instruction, space=space, list_outputs=list_outputs,
        run_outputs=run_outputs, ask_reply=ask_reply)
    summary = asyncio.run(harness.solve(session))
    return harness, session, stub, summary
  finally:
    if saved is None:
      os.environ.pop("SEARCH", None)
    else:
      os.environ["SEARCH"] = saved


SPACE = {"problems": [{"name": "p1", "goal": "max",
                       "variables": [{"name": "a", "options": [1, 2, 3]}],
                       "current": {"a": 1}}]}


def harness_checks():
  # no space.json and no keyword -> nothing runs
  harness, session, stub, summary = run_case(PLAIN_TASK)
  check("no keyword: no list exec", session.list_execs == 0)
  check("no keyword: no run exec", session.run_execs == 0)
  check("no keyword: no ask message",
        not any(ASK_MARKER in t for t in stub.user_texts()))
  check("no keyword: no search log",
        not any(line.startswith("search:") for line in session.logs))

  # keyword without space.json -> exactly one request; still no space ->
  # the run continues without searching
  harness, session, stub, summary = run_case(SEARCH_TASK)
  asks = [t for t in stub.user_texts() if ASK_MARKER in t]
  check("keyword: one request", len(asks) == 1)
  check("request names both files",
        "evaluate.py" in asks[0] and "space.json" in asks[0])
  check("keyword: no search without space", session.list_execs == 0)
  check("keyword: summary intact", summary == "summary")

  # NO_OBJECTIVE accepted: no further search
  harness, session, stub, summary = run_case(
      SEARCH_TASK, ask_reply="NO_OBJECTIVE")
  check("NO_OBJECTIVE: one request",
        len([t for t in stub.user_texts() if ASK_MARKER in t]) == 1)
  check("NO_OBJECTIVE: no search", session.list_execs == 0)

  # space present -> runner written, list + run, gap message contains the
  # best x, then a re-search; stop early once the gap is closed
  harness, session, stub, summary = run_case(
      SEARCH_TASK, space=SPACE,
      run_outputs=[search_result(objective=0.99, current_objective=0.8,
                                 x={"a": 3}),
                   search_result(objective=0.99, current_objective=0.99,
                                 x={"a": 3})])
  check("search: runner written",
      session.written.get("/tmp/ple/search_runner.py") == harness.SEARCH_RUNNER)
  # two problems per sweep: list + 2 runs in sweep 1, list + 2 runs in
  # sweep 2, then the gap is closed and the search stops early
  check("search: two sweeps", session.list_execs == 2
        and session.run_execs == 4)
  gap_texts = [t for t in stub.user_texts() if MESSAGE_MARKER in t]
  check("gap: one message", len(gap_texts) == 1)
  check("gap: message contains the best x", '"a": 3' in gap_texts[0])
  check("gap: message names rebuild and current",
        "rebuild ALL deliverables" in gap_texts[0]
        and '"current"' in gap_texts[0])
  check("gap: log lines", any(
      "search: round=1 problem=p1 mode=exhaustive evals=42 feasible=True"
      " current=0.8 best=0.99 gap=19.2%" in line for line in session.logs))
  check("search: timeout 300", all(
      t == (60 if "search_runner.py value" in c else 300)
      for c, t in zip(session.exec_commands, session.exec_timeouts)
      if "search_runner.py" in c))
  check("search: name shell-quoted", any(
      "search_runner.py run p1 260" in c for c in session.exec_commands))

  # a problem name with a space is quoted for the shell
  harness, session, stub, summary = run_case(
      SEARCH_TASK, space=SPACE,
      list_outputs=('SEARCH_PROBLEMS=["p 1"]',),
      run_outputs=[search_result(objective=0.99, current_objective=0.99)])
  check("quoted name: command", any(
      "search_runner.py run 'p 1' 260" in c
      for c in session.exec_commands))
  check("quoted name: log", any(
      "search: round=1 problem=p 1 " in line for line in session.logs))

  # infeasible -> message contains the rejected_by counts
  harness, session, stub, summary = run_case(
      SEARCH_TASK, space=SPACE,
      run_outputs=[search_result(feasible=False, objective=None,
                                 current_feasible=False,
                                 current_objective=None,
                                 rejected={"wind": 12, "deflection": 3})])
  texts = [t for t in stub.user_texts() if MESSAGE_MARKER in t]
  check("infeasible: message names the limits",
      texts and "wind: 12" in texts[0] and "deflection: 3" in texts[0])
  check("infeasible: log", any(
      "search: round=1 problem=p1 mode=exhaustive evals=42 feasible=False"
      in line for line in session.logs))

  # runner error -> exactly one repair message, then a re-list
  harness, session, stub, summary = run_case(
      SEARCH_TASK, space=SPACE,
      list_outputs=[LIST_ERROR, LIST_OK],
      run_outputs=[search_result(objective=0.99, current_objective=0.99)])
  texts = [t for t in stub.user_texts() if MESSAGE_MARKER in t]
  check("error: one repair message", len(texts) == 1)
  check("error: message quotes the error",
      "SEARCH_ERROR=ValueError" in texts[0])
  check("error: re-listed and searched",
      session.list_execs == 2 and session.run_execs == 2)

  # limits respected: at most 3 sweeps and 2 messages even when it keeps
  # erroring
  harness, session, stub, summary = run_case(
      SEARCH_TASK, space=SPACE, list_outputs=[LIST_ERROR])
  check("limits: at most 3 sweeps", session.list_execs == 3)
  texts = [t for t in stub.user_texts() if MESSAGE_MARKER in t]
  check("limits: at most 2 messages", len(texts) == 2)
  check("limits: summary intact", summary == "summary")

  # SEARCH=0 -> the step never runs and the prompt drops the search rules
  harness, session, stub, summary = run_case(
      SEARCH_TASK, space=SPACE, SEARCH="0")
  check("SEARCH=0: no execs",
      session.list_execs == 0 and session.run_execs == 0)
  check("SEARCH=0: no logs",
      not any(line.startswith("search:") for line in session.logs))
  check("SEARCH=0: prompt unchanged",
      "evaluate.py" not in harness.WORKER_LEDGER)
  harness, _, _, _ = run_case(SEARCH_TASK)
  check("default: prompt carries the search rules",
        "evaluate.py" in harness.WORKER_LEDGER
        and "The harness will search this space." in harness.WORKER_LEDGER)


# ------------------------------------------------------------- direct runs

EVAL_OK = '''
def evaluate(problem, x):
    a, b = x["a"], x["b"]
    return {"feasible": True, "objective": -(a - 3) ** 2 - (b - 2) ** 2 + 10,
            "ratios": {"use": (a + b) / 6.0}}
'''

EVAL_COUPLED = '''
def evaluate(problem, x):
    x1, x2 = x["x1"], x["x2"]
    return {"feasible": True, "objective": x1,
            "ratios": {"coupled": (x1 + x2) / 1.5}}
'''

EVAL_CRASH = '''
def evaluate(problem, x):
    if x["m"] == "bad":
        raise ValueError("no data for this model")
    if x["m"] == "nan":
        return {"feasible": True, "objective": float("nan"), "ratios": {}}
    return {"feasible": True, "objective": {"A": 10, "B": 7, "C": 12}[x["m"]],
            "ratios": {}}
'''

SPACE_EXHAUSTIVE = {
    "problems": [{
        "name": "plates", "goal": "max",
        "variables": [
            {"name": "a", "options": [1, 2, 3, 4]},
            {"name": "b", "options": [0, 1, 2, 3]},
        ],
        "current": {"a": 1, "b": 0},
    }]
}

SPACE_COUPLED = {
    "problems": [{
        "name": "coupled", "goal": "max",
        "variables": [
            {"name": "x1", "min": 0.0, "max": 2.0},
            {"name": "x2", "min": 0.0, "max": 2.0},
        ],
        "current": {"x1": 0.2, "x2": 0.2},
    }]
}

SPACE_CRASH = {
    "problems": [{
        "name": "catalogue", "goal": "max",
        "variables": [{"name": "m", "options": ["A", "B", "C", "bad",
                                               "nan"]}],
        "current": {"m": "A"},
    }]
}


def run_runner(space, evaluate_text, seconds="3"):
  workdir = tempfile.mkdtemp()
  try:
    with open(f"{workdir}/space.json", "w") as h:
      json.dump(space, h)
    with open(f"{workdir}/evaluate.py", "w") as h:
      h.write(evaluate_text)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "search_runner.py"), "run",
         space["problems"][0]["name"], seconds],
        env={**os.environ, "PLE_DIR": workdir}, capture_output=True,
        text=True, timeout=180)
    out = proc.stdout
    mark = out.rfind("SEARCH_RESULT=")
    assert mark != -1, out
    return json.loads(out[mark + len("SEARCH_RESULT="):].splitlines()[0])
  finally:
    import shutil
    shutil.rmtree(workdir, ignore_errors=True)


def runner_checks():
  # exhaustive: small grid fully evaluated, optimum found
  result = run_runner(SPACE_EXHAUSTIVE, EVAL_OK)
  check("runner: exhaustive mode", result["mode"] == "exhaustive")
  check("runner: complete and feasible",
        result["complete"] and result["feasible"])
  check("runner: optimum found",
        abs(result["objective"] - 10.0) < 1e-9
        and result["x"] == {"a": 3, "b": 2})
  check("runner: current scored", result["current_feasible"] is True)

  # sampled: continuous space with a coupled limit; the optimum (x1=1.5,
  # x2=0) needs both variables moved together
  result = run_runner(SPACE_COUPLED, EVAL_COUPLED)
  check("runner: sampled mode", result["mode"] == "sampled")
  check("runner: coupled feasible found", result["feasible"] is True)
  check("runner: coupled near optimum", result["objective"] > 1.0)

  # crashing evaluator: bad points are errors, never a crash; nan is a
  # non-finite result, also just an error
  result = run_runner(SPACE_CRASH, EVAL_CRASH)
  check("runner: crashes are errors, search survives",
        result["feasible"] is True and result["objective"] == 12.0)
  check("runner: errors recorded", bool(result["errors"]))


def main():
  harness_checks()
  runner_checks()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(f"{'PASS' if ok else 'FAIL'}: {name}")
  print(f"\nsearch checks: {len(RESULTS) - len(failed)}/{len(RESULTS)}"
        " passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
