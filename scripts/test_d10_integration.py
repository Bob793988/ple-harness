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

"""Regression checks for the nine D10 integration fixes, plus one
end-to-end order test.

Each numbered case fails on the pre-integration branches and passes after
the fix:
1. clause decisions match by batch number, so repeated labels across
   documents and 2.1/2.10 cannot collide,
2. the margin gate joins ledger.json on id (the check output has no
   demand_source),
3. a final agent step wraps up over budget too; FINALIZE passes 0.9,
4. BlindSession writes (token_used) land on the real session,
5. the forbidden-path guard blocks quoted and relative output paths,
6. a refused blind read does not discard the reply; it is counted,
7. an infeasible current design still names the feasible best,
8. the initial search file request does not consume a fix message,
9. ANCHORS=0 removes the anchors paragraph; MARGIN_PROMPT is gone; the
   divide-by-MARGIN sentence follows SEARCH_WORKER only when SEARCH=1.
Case 10 runs one solve() end to end and asserts the step order
worker -> search -> gate -> anchors -> gate -> clause gate -> register gate
-> verifier.

Runs without real dependencies: `openai` is stubbed, the agent loop and the
session are fakes. harness.py is reloaded per env group because the switches
are read at import time.
"""

import asyncio
import importlib
import json
import os
import pathlib
import sys
import types

os.environ.setdefault("MODEL_NAME", "test-model")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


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
TASK = (
    "Deliver the least-cost design and a requirements register as"
    " `register.csv`."
)
SEARCH_PROBLEMS = 'SEARCH_PROBLEMS=["p1"]'


def search_result(feasible=True, objective=0.99, current_feasible=True,
                  current_objective=0.8, current_failing=None, x=None):
  return "SEARCH_RESULT=" + json.dumps({
      "problem": "p1", "goal": "max", "mode": "exhaustive", "complete": True,
      "evaluations": 42, "feasible": feasible, "x": x or {"a": 3},
      "objective": objective, "current_feasible": current_feasible,
      "current_objective": current_objective,
      "current_failing": current_failing or [],
      "rejected_by": {}, "errors": {}})


def clause_out(missing, uncovered=()):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": "./register.csv", "rows": 4, "clauses": 10,
      "missing": missing, "uncited_docs": []}), "UNCOVERED"]
  lines += [f"- {u}" for u in uncovered]
  lines.append("STATUS_STATEMENTS")
  return "\n".join(lines)


COLLIDE_UNCOVERED = [
    {"document": "wind.md", "clause": "2.1",
     "text": "The design wind speed shall not exceed 40 m/s."},
    {"document": "seismic.md", "clause": "2.1",
     "text": "The base shear shall not exceed 1,200 kN."},
    {"document": "seismic.md", "clause": "2.10",
     "text": "Drift shall not exceed 0.02 of the height."},
]

ANCHORS_FILE = [{"id": "A1", "name": "total applied load", "units": "kN",
                 "case": "wind", "value": 120.0,
                 "basis": [{"factor": 1.4, "clause": "doc.pdf 5.2"}]}]
BLIND_CONFLICT = json.dumps(
    [{"id": "A1", "value": 90.0, "units": "kN", "method": "sum of loads",
      "basis": [{"factor": 1.05, "clause": "doc.pdf 5.2"}]}]
)
ARBITER_REPLY = "1. the wrong assumption is the wind factor, per doc.pdf 5.2"
DECIDER_ROW = json.dumps(
    [{"n": 1, "verdict": "row", "requirement": "wind speed", "value": "40",
      "units": "m/s", "items": "tower"}]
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
  """Fake `taskbridge.Session` with canned outputs for every step."""

  def __init__(self, instruction=TASK, ledger=None, check_rows=None,
               clause_outputs=(), uncovered=None, anchors=ANCHORS_FILE,
               space="{}", space_fails=0, run_outputs=(search_result(),),
               read_fail=()):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.ledger = ledger
    self.check_rows = check_rows
    self.clause_outputs = Canned(list(clause_outputs))
    self.uncovered = uncovered
    self.anchors = anchors
    self.space = space
    self.space_fails = space_fails
    self.run_outputs = Canned(list(run_outputs))
    self.read_fail = set(read_fail)
    self.exec_commands = []
    self.written = {}
    self.logs = []
    self.reads = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    if "check_ledger.py" in command:
      rows = self.check_rows or LEDGER_OK
      return {"exit_code": 0, "output": rows}
    if "PLEDOCS" in command:
      return {"exit_code": 0, "output": "GOVERNING_DOCS\n- spec.md (5 limit"
                                        " lines)\nDO_NOT_CITE"}
    if "PLECLAUSE" in command:
      return {"exit_code": 0, "output": self.clause_outputs.next()}
    if "PLEREG" in command:
      return {"exit_code": 0, "output": "REGISTER_ROWS=4\nREGISTER_RESULT="
                                        + json.dumps(
                                            {"file": "./register.csv",
                                             "rows": 4, "uncited": [],
                                             "dead_cited": 0,
                                             "dead_rows": []})}
    if "search_runner.py list" in command:
      return {"exit_code": 1, "output": SEARCH_PROBLEMS}
    if "search_runner.py run" in command:
      return {"exit_code": 0, "output": self.run_outputs.next()}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    self.reads.append(path)
    if path in self.read_fail:
      raise RuntimeError("missing file")
    if path.endswith("anchors.json"):
      if self.anchors is None:
        raise RuntimeError("missing file")
      return json.dumps(self.anchors).encode()
    if path.endswith("ledger.json"):
      if self.ledger is None:
        raise RuntimeError("missing file")
      return json.dumps(self.ledger).encode()
    if path.endswith("space.json"):
      if self.space is None or self.space_fails > 0:
        if self.space_fails > 0:
          self.space_fails -= 1
        raise RuntimeError("missing file")
      return json.dumps(self.space).encode()
    if path.endswith("uncovered.json"):
      if self.uncovered is None:
        raise RuntimeError("missing file")
      return json.dumps(self.uncovered).encode()
    if path.endswith("register.csv"):
      return b"document,clause,requirement\nspec.md,1.1,loads"
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class AgentStub:
  """Fake `agent`: canned replies per conversation kind, records calls."""

  def __init__(self, blind_reply=BLIND_CONFLICT, arbiter_reply=ARBITER_REPLY,
               decider_reply=DECIDER_ROW, merge_reply="merged",
               fix_reply="summary", ask_reply="summary"):
    self.blind_reply = blind_reply
    self.arbiter_reply = arbiter_reply
    self.decider_replies = (
        list(decider_reply) if isinstance(decider_reply, list)
        else [decider_reply])
    self.decider_calls_n = 0
    self.merge_reply = merge_reply
    self.fix_reply = fix_reply
    self.ask_reply = ask_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False,
                     budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    system = texts[0]
    if "cross-check an engineer's model" in system:
      return self.blind_reply
    if "arbitrate a disagreement" in system:
      return self.arbiter_reply
    if "You decide which clauses" in system:
      reply = self.decider_replies[
          min(self.decider_calls_n, len(self.decider_replies) - 1)]
      self.decider_calls_n += 1
      return reply
    if "Keep every existing correct row" in system:
      return self.merge_reply
    last_user = texts[-1]
    if "the two files it needs are missing" in last_user:
      return self.ask_reply
    if "found gaps the deliverables must close" in last_user:
      return self.fix_reply
    if "an arbiter compared both" in last_user:
      return self.fix_reply
    return "PASS" if "audit whether" in system else "summary"

  def kinds(self):
    """Classifies each call by the prompt that drove it, in order."""
    out = []
    for messages in self.calls:
      system = str(messages[0].get("content", ""))
      texts = [str(m.get("content", "")) for m in messages]
      last_user = texts[-1]
      if "cross-check an engineer's model" in system:
        out.append("blind")
      elif "arbitrate a disagreement" in system:
        out.append("arbiter")
      elif "You decide which clauses" in system:
        out.append("decider")
      elif any("Keep every existing correct row" in text for text in texts):
        out.append("merge")
      elif "the two files it needs are missing" in last_user:
        out.append("search_ask")
      elif "found gaps the deliverables must close" in last_user:
        out.append("search_fix")
      elif "an arbiter compared both" in last_user:
        out.append("anchor_fix")
      elif "You plan an engineering task" in system:
        out.append("planner")
      elif "audit whether" in system:
        out.append("verifier")
      else:
        out.append("worker")
    return out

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


DEFAULT_ENV = {"LEDGER": "1", "REGISTER": "1", "CLAUSES": "1",
               "SEARCH": "1", "ANCHORS": "1", "MARGIN": "0.85"}


def run_case(session, stub, **env):
  saved = {key: os.environ.get(key) for key in DEFAULT_ENV}
  os.environ.update({key: str(value) for key, value in DEFAULT_ENV.items()})
  os.environ.update({key: str(value) for key, value in env.items()})
  try:
    import harness  # noqa: PLC0415
    importlib.reload(harness)
    harness.agent = stub
    summary = asyncio.run(harness.solve(session))
    return harness, summary
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def case_1():
  """Fix 1: batch numbers, not clause labels, match the decisions."""
  session = Session(clause_outputs=[clause_out(3)], uncovered=COLLIDE_UNCOVERED)
  stub = AgentStub(decider_reply=json.dumps([
      {"n": 1, "verdict": "row", "requirement": "wind speed", "value": "40",
       "units": "m/s", "items": "tower"},
      {"n": 2, "verdict": "row", "requirement": "base shear",
       "value": "1,200", "units": "kN", "items": "tower"},
      {"n": 3, "verdict": "none", "reason": "background"},
  ]))
  run_case(session, stub)
  prompt = "\n".join(stub.user_texts())
  check("1: clauses numbered in the batch",
      "- 1. wind.md | 2.1 |" in prompt and "- 2. seismic.md | 2.1 |" in prompt
      and "- 3. seismic.md | 2.10 |" in prompt)
  rows = json.loads(session.written["/tmp/ple/register_rows.json"])
  check("1: repeated labels route to the right documents",
      rows[0]["document"] == "wind.md" and rows[0]["requirement"]
      == "wind speed"
      and rows[1]["document"] == "seismic.md" and rows[1]["requirement"]
      == "base shear")
  check("1: 2.1 does not collide with 2.10",
      not any(row["clause"] == "2.10" for row in rows))


def case_1b():
  """Fix 1 follow-up: the re-ask keeps the original batch numbers."""
  six = [
      {"document": "wind.md", "clause": "2.1",
       "text": "The design wind speed shall not exceed 40 m/s."},
      {"document": "seismic.md", "clause": "3.2",
       "text": "The base shear shall be computed per the code."},
      {"document": "wind.md", "clause": "2.2",
       "text": "Loads shall be combined with a factor of 1.35."},
      {"document": "wind.md", "clause": "4.1",
       "text": "Deflections are limited to serviceability limits."},
      {"document": "seismic.md", "clause": "3.5",
       "text": "Diaphragm shear shall not exceed 300 kN."},
      {"document": "seismic.md", "clause": "5.1",
       "text": "Drift limits follow the referenced standard."},
  ]
  first = json.dumps([
      {"n": 1, "verdict": "row", "requirement": "wind speed", "value": "40",
       "units": "m/s", "items": "tower"},
      {"n": 3, "verdict": "row", "requirement": "load combination",
       "value": "1.35", "units": "-", "items": "tower"},
      {"n": 4, "verdict": "none", "reason": "background"},
      {"n": 6, "verdict": "none", "reason": "scope"},
  ])
  second = json.dumps([
      {"n": 2, "verdict": "none", "reason": "scope statement"},
      {"n": 5, "verdict": "row", "requirement": "diaphragm shear",
       "value": "300", "units": "kN", "items": "roof"},
  ])
  session = Session(clause_outputs=[clause_out(6)], uncovered=six)
  stub = AgentStub(decider_reply=[first, second])
  run_case(session, stub)
  decider_prompts = [
      "\n".join(str(m.get("content", "")) for m in messages)
      for messages in stub.calls
      if "You decide which clauses" in str(messages[0].get("content", ""))]
  check("1b: two decider conversations", len(decider_prompts) == 2)
  check("1b: the re-ask keeps the original numbers",
      "- 2. seismic.md | 3.2 |" in decider_prompts[1]
      and "- 5. seismic.md | 3.5 |" in decider_prompts[1]
      and "- 1. " not in decider_prompts[1])
  rows = json.loads(session.written["/tmp/ple/register_rows.json"])
  check("1b: the row verdict lands on its own document",
      any(row["clause"] == "3.5" and row["requirement"] == "diaphragm shear"
          and row["document"] == "seismic.md" for row in rows)
      and not any(row["clause"] == "3.2" for row in rows))
  nones = json.loads(session.written["/tmp/ple/no_requirements.json"])
  check("1b: the none verdict lands on clause 3.2", any(
      entry["clause"] == "3.2" for entry in nones))


def case_2():
  """Fix 2: the margin gate joins ledger.json on id, not check output."""
  ledger = [
      {"id": "L1", "demand_source": "analysis"},
      {"id": " L2 ", "demand_source": "given"},
  ]
  check_rows = json.dumps([
      {"id": "L1", "demand": 90, "limit": 100, "ratio": 0.9, "pass": True},
      {"id": "L2", "demand": 90, "limit": 100, "ratio": 0.9, "pass": True},
  ])
  session = Session(ledger=ledger, check_rows=check_rows)
  stub = AgentStub()
  run_case(session, stub)
  check("2: margin_rows counts only the analysis row", any(
      "gate: margin_rows=1" in line for line in session.logs))
  margins = [
      text for text in stub.user_texts() if "required design margin" in text]
  check("2: margin message names L1, not L2", len(margins) == 1
      and "L1" in margins[0] and "L2" not in margins[0])


def case_3():
  """Fix 3: a final step wraps up over budget; budget_share=0.9 is freer."""
  os.environ.update({key: str(value) for key, value in DEFAULT_ENV.items()})
  os.environ["TOKEN_BUDGET"] = "1000"
  import harness  # noqa: PLC0415
  importlib.reload(harness)

  class Reply:
    def __init__(self):
      message = types.SimpleNamespace(
          content="working", tool_calls=None,
          model_dump=lambda exclude_none=True: {
              "role": "assistant", "content": "working"})
      choice = types.SimpleNamespace(message=message, finish_reason="stop")
      usage = types.SimpleNamespace(
          prompt_tokens=60, completion_tokens=40,
          prompt_tokens_details=None)
      self.choices = [choice]
      self.usage = usage

  calls = []

  async def create(**kwargs):
    calls.append({**kwargs, "messages": list(kwargs["messages"])})
    return Reply()

  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=types.SimpleNamespace(
          create=create)))

  class BudgetSession:
    def __init__(self):
      self.token_used = 0
      self.workdir = "/task"

    def time_left(self):
      return None

    async def log(self, text):
      pass

    async def usage(self, *args):
      pass

  session = BudgetSession()
  messages = [
      {"role": "system", "content": "system prompt"},
      {"role": "user", "content": "task"},
  ]

  async def run():
    session.token_used = 700
    await harness.agent(session, messages, harness.TOOLS, 60, final=True)
    final_messages = [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "task"},
    ]
    await harness.agent(
        session, final_messages, harness.TOOLS, 60, final=True,
        budget_share=0.9)

  asyncio.run(run())
  check("3: a final step wraps up at the default share", any(
      "Time is up" in str(m.get("content", "")) for m in calls[0]["messages"]))
  check("3: FINALIZE's 0.9 share does not wrap up", not any(
      "Time is up" in str(m.get("content", "")) for m in calls[1]["messages"]))
  os.environ.pop("TOKEN_BUDGET", None)
  importlib.reload(harness)


def case_4():
  """Fix 4: BlindSession attribute writes land on the wrapped session."""
  import harness  # noqa: PLC0415
  importlib.reload(harness)

  class Real:
    def __init__(self):
      self.token_used = 0
      self.workdir = "/task"

  real = Real()
  wrapper = harness.BlindSession(real)
  wrapper.token_used = 123
  check("4: token_used lands on the real session", real.token_used == 123)
  wrapper.refused = 5
  check("4: the wrapper keeps its own counters",
      wrapper.refused == 5 and not hasattr(real, "refused"))

  async def read(path):
    return b""

  real.read_file = read
  try:
    asyncio.run(wrapper.read_file("/tmp/ple/anchors.json"))
    check("4: forbidden read still refused", False)
  except ValueError:
    check("4: forbidden read still refused", True)


def case_5():
  """Fix 5: the guard blocks every output-path spelling, no false alarms."""
  import harness  # noqa: PLC0415
  importlib.reload(harness)
  blocked = [
      "cat output/x", "open('output/x')", 'open("output/x")', "ls ./output",
      "/a/b/output/c", "output/summary.md",
  ]
  allowed = [
      "check_output(", "capture_output=True", "output = run()",
      "subprocess.run(cmd, stdout=out)", "cat outputs/x",
  ]
  ok = True
  for text in blocked:
    if not harness.FORBIDDEN_PATH.search(text):
      ok = False
      check(f"5: blocks {text!r}", False)
  for text in allowed:
    if harness.FORBIDDEN_PATH.search(text):
      ok = False
      check(f"5: allows {text!r}", False)
  check("5: blocked and allowed spellings", ok)


def case_6():
  """Fix 6: a refused blind read is counted, the reply still counts."""
  session = Session()
  stub = AgentStub(blind_reply=json.dumps([
      {"id": "A1", "value": 90.0, "units": "kN", "method": "sum",
       "basis": [{"factor": 1.05, "clause": "doc.pdf 5.2"}]}]))

  original = AgentStub.__call__

  async def call(self, session, messages, tools, until, final=False,
                 budget_share=0.7):
    if "cross-check an engineer's model" in str(messages[0].get("content")):
      for command, kind in (("cat /tmp/ple/anchors.json", "exec"),
                            ("output/summary.md", "read")):
        try:
          if kind == "exec":
            await session.exec(command)
          else:
            await session.read_file(command)
        except ValueError:
          pass
    return await original(self, session, messages, tools, until, final,
                          budget_share)

  AgentStub.__call__ = call
  try:
    run_case(session, stub)
  finally:
    AgentStub.__call__ = original
  check("6: the refusal is counted", any(
      "anchors: refused=2" in line for line in session.logs))
  check("6: the reply still reaches the arbiter", "arbiter" in stub.kinds())
  check("6: nothing is discarded", not any(
      "discarded" in line for line in session.logs))


def case_7():
  """Fix 7: an infeasible current design still names the feasible best."""
  gap = search_result(feasible=True, objective=10.0,
                      current_feasible=False, current_objective=8.0,
                      current_failing=["wind ratio"], x={"a": 7})
  session = Session(space={"problems": []}, run_outputs=[gap])
  stub = AgentStub()
  run_case(session, stub)
  messages = [
      text for text in stub.user_texts()
      if "found gaps the deliverables must close" in text]
  check("7: the message names the broken limit", any(
      "it breaks wind ratio" in text for text in messages))
  check("7: the message carries the best design", any(
      '"a": 7' in text and "10" in text for text in messages))


def case_8():
  """Fix 8: the initial file request does not consume a fix message."""
  gap = search_result(feasible=True, objective=10.0, current_objective=8.0)
  session = Session(space_fails=1, run_outputs=[gap, gap, gap, gap])
  stub = AgentStub()
  run_case(session, stub)
  asks = [text for text in stub.user_texts()
          if "the two files it needs are missing" in text]
  fixes = [text for text in stub.user_texts()
           if "found gaps the deliverables must close" in text]
  check("8: one request plus two fix messages",
      len(asks) == 1 and len(fixes) == 2)


def case_9():
  """Fix 9: switch semantics in WORKER_LEDGER and no MARGIN_PROMPT."""
  os.environ.update({key: str(value) for key, value in DEFAULT_ENV.items()})
  import harness  # noqa: PLC0415
  importlib.reload(harness)
  check("9: MARGIN_PROMPT is gone", not hasattr(harness, "MARGIN_PROMPT"))
  check("9: anchors paragraph present when ANCHORS=1", any(
      "anchors.json" in str(row) for row in [harness.WORKER_LEDGER]))
  check("9: divide-by-MARGIN sentence after SEARCH_WORKER when SEARCH=1",
      "divide every" in harness.WORKER_LEDGER)
  os.environ["ANCHORS"] = "0"
  importlib.reload(harness)
  check("9: ANCHORS=0 removes the anchors paragraph",
      "anchors.json" not in harness.WORKER_LEDGER)
  os.environ["ANCHORS"] = "1"
  os.environ["SEARCH"] = "0"
  importlib.reload(harness)
  check("9: SEARCH=0 removes the divide-by-MARGIN sentence",
      "divide every" not in harness.WORKER_LEDGER)
  os.environ["SEARCH"] = "1"
  importlib.reload(harness)


def case_10():
  """End to end: every step runs in the directed order."""
  session = Session(
      clause_outputs=[clause_out(1)],
      uncovered=[{"document": "spec.md", "clause": "2.1",
                  "text": "The design wind speed shall not exceed 40 m/s."}],
      run_outputs=[search_result(objective=10.0, current_objective=8.0),
                   search_result(objective=8.0, current_objective=8.0)])
  stub = AgentStub(fix_reply="s" * 250)
  run_case(session, stub)
  kinds = stub.kinds()
  check("10: step order", kinds == [
      "planner", "worker", "search_fix", "blind", "arbiter", "anchor_fix",
      "decider", "merge", "verifier"])
  gate_execs = [
      command for command in session.exec_commands if "check_ledger.py"
      in command]
  search_execs = [
      command for command in session.exec_commands if "search_runner.py run"
      in command]
  anchor_logs = [line for line in session.logs if line.startswith("anchors:")]
  check("10: search runs before the first gate", session.exec_commands.index(
      next(c for c in search_execs)) < session.exec_commands.index(
          next(c for c in gate_execs)))
  check("10: the gate re-runs after an anchor finding", len(gate_execs) == 2)
  check("10: anchors logged before the clause gate", any(
      "anchors: n=1 conflicts=1" in line for line in anchor_logs))
  check("10: the anchor finding reached the worker", any(
      "an arbiter compared both" in text for text in stub.user_texts()))
  check("10: clause log follows the anchors round", any(
      "clauses: round=1" in line for line in session.logs))


def main():
  case_1()
  case_1b()
  case_2()
  case_3()
  case_4()
  case_5()
  case_6()
  case_7()
  case_8()
  case_9()
  case_10()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS" if ok else "FAIL") + f": {name}")
  total, passed = len(RESULTS), len(RESULTS) - len(failed)
  print(f"\nD10 integration checks: {passed}/{total} passed")
  return 0 if not failed else 1


if __name__ == "__main__":
  sys.exit(main())
