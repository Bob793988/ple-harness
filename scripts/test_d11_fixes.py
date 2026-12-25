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

"""Regression checks for the three D11 fixes from the first real D10 run.

1. The register survives later worker rounds: the next work message after a
   clause-gate merge is prefixed with the master-copy note, the good
   register is saved byte-exactly inside the container (a "path!member"
   register inside an archive included), and a shrunken register is
   restored (at most twice),
2. a constant objective (>= 10 evaluations, one distinct value) routes a
   fix message, and 100+ evaluations with no rejection add the limits
   line; the log carries distinct=D,
3. consecutive 429s step the reasoning effort down the ladder
   (default -> high -> medium -> low, skipping levels at or above the
   default); the lower level holds for the next 10 requests, the step
   restarts the retry waits, and the effort recovers one level up inside
   the same step once the hold runs out; only 429s count;
   EFFORT_FALLBACK=0 restores the single-level behavior.

Each case fails on aca1438 (fixes 1-3) or 61b77e7 (the review fixes) and
passes after the fix. Runs without real dependencies: `openai` is stubbed,
the agent loop and the session are fakes - except the register-copy case,
which builds a real submission.zip and runs the real copy script through
a local bash. harness.py is reloaded per env group because the switches
are read at import time.
"""

import asyncio
import importlib
import io
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import types
import zipfile

os.environ.setdefault("MODEL_NAME", "test-model")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


class _FakeClient:
  def __init__(self, **kwargs):
    pass


class _APIError(Exception):
  def __init__(self, status_code=None):
    super().__init__(f"status {status_code}")
    self.status_code = status_code


sys.modules["openai"] = types.SimpleNamespace(
    AsyncOpenAI=_FakeClient, APIError=_APIError
)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def clause_out(rows, missing, uncovered=(), register="./register.csv"):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": register, "rows": rows, "clauses": 109,
      "missing": missing, "uncited_docs": []}), "UNCOVERED"]
  lines += [f"- {u}" for u in uncovered]
  lines.append("STATUS_STATEMENTS")
  return "\n".join(lines)


GOOD_ROWS = "document,clause,requirement,value\n" + "\n".join(
    f"spec.md,2.{i},wind speed,40" for i in range(1, 52)
)
TASK = (
    "Deliver the least-cost life-cycle design and a requirements register"
    " as `register.csv`."
)
DECIDER_ROW = json.dumps(
    [{"n": 1, "verdict": "row", "requirement": "wind speed", "value": "40",
      "units": "m/s", "items": "tower"}]
)
MERGE_NOTE = "The register was extended by another engineer"
RESTORE_MARKER = "The register lost rows in the last round"
FAKE_MARKER = "The objective is the same for every design"
NO_REJECT_MARKER = "No limit ever rejects a design"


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
  """Fake `taskbridge.Session` with canned register and runner outputs."""

  def __init__(self, instruction=TASK, clause_outputs=(), uncovered=None,
               register_reads=(GOOD_ROWS,), run_outputs=(),
               check_rows="[]", space="{}"):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.clause_outputs = Canned(list(clause_outputs))
    self.uncovered = uncovered
    self.register_reads = Canned(list(register_reads))
    self.run_outputs = Canned(list(run_outputs))
    self.check_rows = check_rows
    self.space = space
    self.exec_commands = []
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
      return {"exit_code": 0, "output": self.check_rows}
    if "PLEDOCS" in command:
      return {"exit_code": 0, "output": "GOVERNING_DOCS\n- spec.md (5 limit"
                                        " lines)\nDO_NOT_CITE"}
    if "PLECLAUSE" in command:
      return {"exit_code": 0, "output": self.clause_outputs.next()}
    if "PLECOPY" in command:
      argv = shlex.split(command.split("<<")[0])
      src, base = argv[-2], argv[-1]
      member = src.partition("!")[2] or src
      return {"exit_code": 0, "output": "REGISTER_COPY=" + base + "."
              + member.rsplit(".", 1)[-1].lower()}
    if "PLEREG" in command:
      return {"exit_code": 0, "output": "REGISTER_ROWS=51\nREGISTER_RESULT="
                                        + json.dumps(
                                            {"file": "./register.csv",
                                             "rows": 51, "uncited": [],
                                             "dead_cited": 0,
                                             "dead_rows": []})}
    if "search_runner.py list" in command:
      return {"exit_code": 1, "output": 'SEARCH_PROBLEMS=["p1"]'}
    if "search_runner.py run" in command:
      return {"exit_code": 0, "output": self.run_outputs.next()}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("uncovered.json"):
      if self.uncovered is None:
        raise RuntimeError("missing file")
      return json.dumps(self.uncovered).encode()
    if path.endswith("register.csv"):
      return self.register_reads.next().encode()
    if "register_example" in path:
      return self.register_reads.next().encode()
    if path.endswith("space.json"):
      if self.space is None:
        raise RuntimeError("missing file")
      return json.dumps(self.space).encode()
    if path.endswith("ledger.json"):
      return b"[]"
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class AgentStub:
  """Fake `agent`: canned replies per conversation kind, records calls."""

  def __init__(self, decider_reply=DECIDER_ROW, merge_reply="merged",
               verifier_reply="PASS", fix_reply="summary",
               search_reply="summary"):
    self.decider_replies = (
        list(decider_reply) if isinstance(decider_reply, list)
        else [decider_reply])
    self.decider_calls_n = 0
    self.verifier_replies = (
        list(verifier_reply) if isinstance(verifier_reply, list)
        else [verifier_reply])
    self.verifier_calls_n = 0
    self.merge_reply = merge_reply
    self.fix_reply = fix_reply
    self.search_reply = search_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False,
                     budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    system = texts[0]
    last_user = texts[-1]
    if "You decide which clauses" in system:
      reply = self.decider_replies[
          min(self.decider_calls_n, len(self.decider_replies) - 1)]
      self.decider_calls_n += 1
      return reply
    if any("Keep every existing correct row" in t for t in texts):
      return self.merge_reply
    if "audit whether" in system:
      reply = self.verifier_replies[
          min(self.verifier_calls_n, len(self.verifier_replies) - 1)]
      self.verifier_calls_n += 1
      return reply
    if "found gaps the deliverables must close" in last_user:
      return self.search_reply
    if RESTORE_MARKER in last_user:
      return self.merge_reply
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

  def texts_with(self, marker):
    return [text for text in self.user_texts() if marker in text]


DEFAULT_ENV = {"LEDGER": "1", "REGISTER": "1", "CLAUSES": "1",
               "SEARCH": "0", "ANCHORS": "1", "MARGIN": "0.85",
               "EFFORT_FALLBACK": "1", "REASONING_EFFORT": "high"}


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
  """Fix 1: the register survives later worker rounds."""
  session = Session(
      clause_outputs=[
          clause_out(51, 3, ["spec.md | 2.1 | wind speed"]),
          clause_out(51, 0),
          clause_out(20, 2),
          clause_out(51, 0),
      ],
      uncovered=[{"document": "spec.md", "clause": "2.1",
                  "text": "The design wind speed shall not exceed 40 m/s."}])
  stub = AgentStub(verifier_reply=[
      "FAIL: register.csv rows are wrong",
      "PASS",
  ])
  run_case(session, stub)
  notes = stub.texts_with(MERGE_NOTE)
  check("1: the next work message carries the master-copy note",
      len(notes) >= 1 and notes[0].startswith(MERGE_NOTE))
  check("1: the note precedes the register text in that message",
      notes and notes[0].index(MERGE_NOTE)
      < notes[0].index("A reviewer checked your files"))
  check("1: the good register is saved", any(
      "clauses: saved rows=51 missing=0" in line for line in session.logs))
  check("1: a shrunken register is restored", any(
      "clauses: restored rows=20->51 missing=0" in line
      for line in session.logs))
  restores = stub.texts_with(RESTORE_MARKER)
  check("1: the restore names register_good and register_rows.json",
      len(restores) == 1 and "/tmp/ple/register_good.csv" in restores[0]
      and "/tmp/ple/register_rows.json" in restores[0])


def case_2():
  """Fix 2: a constant objective routes a fix message and is logged."""
  constant = "SEARCH_RESULT=" + json.dumps({
      "problem": "p1", "goal": "min", "mode": "exhaustive", "complete": True,
      "evaluations": 216, "feasible": True, "x": {"a": 3},
      "objective": 1.0, "current_feasible": True, "current_objective": 1.0,
      "current_failing": [], "objective_min": 1.0, "objective_max": 1.0,
      "distinct_objectives": 1, "rejected_by": {}, "errors": {}})
  session = Session(run_outputs=[constant])
  stub = AgentStub()
  run_case(session, stub, SEARCH="1")
  fixes = stub.texts_with("found gaps the deliverables must close")
  check("2: the constant objective routes a fix message", any(
      FAKE_MARKER in text for text in fixes))
  check("2: 100+ evaluations with no rejection add the limits line", any(
      NO_REJECT_MARKER in text for text in fixes))
  check("2: the log carries distinct=D", any(
      "distinct=1" in line for line in session.logs))


def case_3():
  """Fix 3: consecutive 429s step the effort down; only 429s count."""
  os.environ.update({key: str(value) for key, value in DEFAULT_ENV.items()})
  import harness  # noqa: PLC0415
  importlib.reload(harness)
  harness.RETRY_WAITS = (0,) * 8

  class Reply:
    def __init__(self):
      message = types.SimpleNamespace(
          content="ok", tool_calls=None,
          model_dump=lambda exclude_none=True: {
              "role": "assistant", "content": "ok"})
      choice = types.SimpleNamespace(message=message, finish_reason="stop")
      usage = types.SimpleNamespace(
          prompt_tokens=10, completion_tokens=5,
          prompt_tokens_details=None)
      self.choices = [choice]
      self.usage = usage

  class Completions:
    def __init__(self, errors):
      self.errors = list(errors)
      self.calls = []

    async def create(self, **kwargs):
      self.calls.append(kwargs)
      if self.errors:
        raise self.errors.pop(0)
      return Reply()

  class Session3:
    def __init__(self):
      self.workdir = "/task"
      self.final_message = ""

    def time_left(self):
      return None

    async def log(self, text):
      self.logs = getattr(self, "logs", [])
      self.logs.append(text)

    async def usage(self, *args):
      pass

  messages = [
      {"role": "system", "content": "system prompt"},
      {"role": "user", "content": "task"},
  ]

  session = Session3()
  completions = Completions([_APIError(429) for _ in range(4)])
  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=completions))
  asyncio.run(harness.agent(session, messages, harness.TOOLS, 60))
  check("3: four 429s step down one level",
      completions.calls[-1]["reasoning_effort"] == "medium")
  check("3: the step-down is logged", any(
      "effort: medium after 4 x 429" in line
      for line in session.logs))
  completions2 = Completions([])
  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=completions2))
  asyncio.run(harness.agent(session, messages, harness.TOOLS, 60))
  check("3: the lower level holds for the next requests",
      completions2.calls[0]["reasoning_effort"] == "medium")

  session = Session3()
  completions3 = Completions(
      [_APIError(429)] * 3 + [_APIError(500)] + [_APIError(429)])
  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=completions3))
  asyncio.run(harness.agent(session, messages, harness.TOOLS, 60))
  check("3: a non-429 error breaks the consecutive run",
      completions3.calls[-1]["reasoning_effort"] == "high")

  session = Session3()
  completions4 = Completions([_APIError(429) for _ in range(4)])
  os.environ["EFFORT_FALLBACK"] = "0"
  importlib.reload(harness)
  harness.RETRY_WAITS = (0,) * 8
  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=completions4))
  asyncio.run(harness.agent(session, messages, harness.TOOLS, 60))
  check("3: EFFORT_FALLBACK=0 keeps the single level",
      completions4.calls[-1]["reasoning_effort"] == "high")
  os.environ.pop("EFFORT_FALLBACK", None)
  importlib.reload(harness)


class LocalSession(Session):
  """Fake session whose register copies run for real through local bash.

  The copy command is executed with subprocess in `tmpdir`, so the actual
  REGISTER_COPY script reads and writes real files; read_file refuses
  "path!member" paths like a real container and otherwise reads real
  files from disk when they exist.
  """

  def __init__(self, tmpdir, **kwargs):
    super().__init__(**kwargs)
    self.tmpdir = str(tmpdir)
    self.workdir = self.tmpdir

  async def exec(self, command, timeout_sec=120):
    if "PLECOPY" in command:
      proc = subprocess.run(
          ["bash", "-c", command], cwd=self.tmpdir, capture_output=True,
          text=True,
      )
      return {"exit_code": proc.returncode, "output": proc.stdout}
    return await super().exec(command, timeout_sec)

  async def read_file(self, path):
    if "!" in path:
      raise RuntimeError("missing file")
    candidate = pathlib.Path(path)
    if candidate.exists():
      return candidate.read_bytes()
    return await super().read_file(path)


def clean_copies():
  for path in ("register_good.csv", "register_good.xlsx",
               "register_example.csv", "register_example.xlsx"):
    pathlib.Path("/tmp/ple", path).unlink(missing_ok=True)


def case_4():
  """Fix 1 for real files: the register copy is byte-exact from a zip."""
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_case4_"))
  csv_rows = "document,clause,requirement,value\nspec.md,2.1,wind speed,40\n"
  xlsx_buf = io.BytesIO()
  with zipfile.ZipFile(xlsx_buf, "w") as zf:
    zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
    zf.writestr(
        "xl/worksheets/sheet1.xml", "<row><c><v>40</v></c></row>")
  xlsx_bytes = xlsx_buf.getvalue()
  with zipfile.ZipFile(tmp / "submission.zip", "w") as zf:
    zf.writestr("constraint_register.csv", csv_rows)
    zf.writestr("constraint_register.xlsx", xlsx_bytes)
  uncovered = [{"document": "spec.md", "clause": "2.1",
                "text": "The design wind speed shall not exceed 40 m/s."}]
  try:
    clean_copies()
    reg = "./submission.zip!constraint_register.csv"
    session = LocalSession(tmp, clause_outputs=[
        clause_out(51, 3, ["spec.md | 2.1 | wind speed"], register=reg),
        clause_out(51, 0, register=reg),
        clause_out(51, 0, register=reg),
    ], uncovered=uncovered)
    stub = AgentStub()
    run_case(session, stub)
    good = pathlib.Path("/tmp/ple/register_good.csv")
    check("4: the zip csv register is copied byte-exact",
          good.exists() and good.read_text() == csv_rows)
    check("4: the csv save is logged with rows and missing", any(
        "clauses: saved rows=51 missing=0" in line for line in session.logs))
    check("4: the decider gets the real format example", any(
        "spec.md,2.1,wind speed,40" in text for text in stub.user_texts()))
    regx = "./submission.zip!constraint_register.xlsx"
    session2 = LocalSession(tmp, clause_outputs=[
        clause_out(51, 3, ["spec.md | 2.1 | wind speed"], register=regx),
        clause_out(51, 0, register=regx),
        clause_out(51, 0, register=regx),
    ], uncovered=uncovered)
    run_case(session2, AgentStub())
    sheet = b"<row><c><v>40</v></c></row>"
    good_x = pathlib.Path("/tmp/ple/register_good.xlsx")
    check("4: the zip xlsx register is copied byte-exact", good_x.exists()
          and zipfile.ZipFile(good_x).read("xl/worksheets/sheet1.xml")
          == sheet)
    check("4: the xlsx save is logged with rows and missing", any(
        "clauses: saved rows=51 missing=0" in line for line in session2.logs))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)
    clean_copies()


def case_5():
  """Fix 3 continued: the effort recovers inside one long agent step."""
  os.environ.update({key: str(value) for key, value in DEFAULT_ENV.items()})
  import harness  # noqa: PLC0415
  importlib.reload(harness)
  harness.RETRY_WAITS = (0,) * 8

  def reply(tool_call):
    if tool_call:
      call = {"id": "c1", "type": "function",
              "function": {"name": "bash", "arguments": "{}"}}
      message = types.SimpleNamespace(
          content="", tool_calls=[call],
          model_dump=lambda exclude_none=True: {
              "role": "assistant", "content": "", "tool_calls": [call]})
      choice = types.SimpleNamespace(
          message=message, finish_reason="tool_calls")
    else:
      message = types.SimpleNamespace(
          content="ok", tool_calls=None,
          model_dump=lambda exclude_none=True: {
              "role": "assistant", "content": "ok"})
      choice = types.SimpleNamespace(message=message, finish_reason="stop")
    usage = types.SimpleNamespace(
        prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None)
    return types.SimpleNamespace(choices=[choice], usage=usage)

  class Completions:
    def __init__(self, errors, tool_successes):
      self.errors = list(errors)
      self.tool_successes = tool_successes
      self.calls = []

    async def create(self, **kwargs):
      self.calls.append(kwargs)
      if self.errors:
        raise self.errors.pop(0)
      if self.tool_successes > 0:
        self.tool_successes -= 1
        return reply(True)
      return reply(False)

  class Session5:
    def __init__(self):
      self.workdir = "/task"
      self.final_message = ""
      self.logs = []

    def time_left(self):
      return None

    async def log(self, text):
      self.logs.append(text)

    async def usage(self, *args):
      pass

  async def run_tool(session, function, images=None):
    return "[]"

  harness.run_tool = run_tool
  messages = [
      {"role": "system", "content": "system prompt"},
      {"role": "user", "content": "task"},
  ]
  session = Session5()
  completions = Completions([_APIError(429) for _ in range(4)], 21)
  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=completions))
  asyncio.run(harness.agent(session, messages, harness.TOOLS, 60))
  check("5: the effort returns to the default inside the same step",
      completions.calls[-1]["reasoning_effort"] == "high")
  check("5: the recovery is logged", any(
      "effort: high restored" in line for line in session.logs))
  check("5: the step-down happened first", any(
      "effort: medium after 4 x 429" in line for line in session.logs))

  session = Session5()
  completions2 = Completions([_APIError(429) for _ in range(8)], 0)
  harness.RETRY_WAITS = (0.01,) * 3
  harness.client = types.SimpleNamespace(
      chat=types.SimpleNamespace(completions=completions2))
  raised = None
  try:
    asyncio.run(harness.agent(session, messages, harness.TOOLS, 60))
  except Exception as exc:  # pylint: disable=broad-except
    raised = exc
  check("5: the step-down restarts the retry waits", raised is None and
        completions2.calls[-1]["reasoning_effort"] == "low")
  check("5: both step-downs are logged", any(
      "effort: low after 6 x 429" in line for line in session.logs))


def main():
  case_1()
  case_2()
  case_3()
  case_4()
  case_5()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS" if ok else "FAIL") + f": {name}")
  total, passed = len(RESULTS), len(RESULTS) - len(failed)
  print(f"\nD11 fix checks: {passed}/{total} passed")
  return 0 if not failed else 1


if __name__ == "__main__":
  sys.exit(main())
