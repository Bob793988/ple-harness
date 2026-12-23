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

"""Unit-style checks for the D8 register-first feature in harness.solve().

Cases:
1. register asked and complete -> no register fix round, worker got the
   governing documents and DO_NOT_CITE list,
2. one uncited governing document -> exactly one register fix round naming
   it with its candidate lines,
3. task does not ask for a register -> feature inactive,
4. REGISTER=0 -> old behavior even for a register task,
5. document-scan failure -> the run continues without a register round.

Runs without real dependencies: `openai` is stubbed, the agent loop and the
session are fakes. harness.py is reloaded per case because LEDGER and
REGISTER are read at import time.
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

OK_RESULT = {
    "exit_code": 0,
    "output": '[{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0,'
              ' "pass": true}]',
}
SCAN_OUT = """DOCS=2 DEAD=1 UNREAD=0 CANDIDATES_TOTAL=2 DROPPED=0
GOVERNING_DOCS
  docs/criteria.md (2 limit lines)
  docs/DC-99_memo.docx (45 limit lines)
DO_NOT_CITE
  docs/archive-notes.txt"""
CANDIDATES = (
    "1. docs/criteria.md:1: The reactor shall not exceed 120 degC.\n"
    "2. docs/DC-99_memo.docx:2: The membrane shall be at least 0.2 mm thick."
)
LEDGER_OK = json.dumps([
    {"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True},
])
REGISTER_TASK = (
    "Deliver a requirements register as a csv."
    " The report `summary.pdf` must be included."
)
# D9-B clause scan: full coverage by default, so no clause repair rounds in
# the D8 register cases
CLAUSE_OUT = (
    "CLAUSE_RESULT="
    + json.dumps(
        {"register": "./register.csv", "rows": 4, "clauses": 10,
         "missing": 0, "uncited_docs": []}
    )
    + "\nUNCOVERED\nSTATUS_STATEMENTS"
)


def register_out(uncited, dead_cited=0, dead_rows=()):
  return "REGISTER_ROWS=4\nREGISTER_RESULT=" + json.dumps(
      {"file": "./register.csv", "rows": 4,
       "uncited": uncited, "dead_cited": dead_cited,
       "dead_rows": list(dead_rows)}
  )


class GateSession:
  """Fake `taskbridge.Session` with canned scan, gate and register results."""

  def __init__(
      self,
      instruction,
      scan_raised=False,
      register_result=None,
  ):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.scan_raised = scan_raised
    self.register_result = register_result or register_out([])
    self.exec_count = 0
    self.doc_execs = 0
    self.gate_execs = 0
    self.reg_execs = 0
    self.pkg_execs = 0
    self.clause_execs = 0
    self.clause_result = CLAUSE_OUT
    self.exec_commands = []
    self.exec_timeouts = []
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_count += 1
    self.exec_commands.append(command)
    self.exec_timeouts.append(timeout_sec)
    if "check_ledger.py" in command:
      self.gate_execs += 1
      return dict(OK_RESULT)
    if "PLEDOCS" in command:
      self.doc_execs += 1
      if self.scan_raised:
        raise RuntimeError("evaluator unreachable")
      return {"exit_code": 0, "output": SCAN_OUT}
    if "PLECLAUSE" in command:
      self.clause_execs += 1
      return {"exit_code": 0, "output": self.clause_result}
    if "PLEREG" in command:
      self.reg_execs += 1
      return {"exit_code": 0, "output": self.register_result}
    self.pkg_execs += 1
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("candidates.txt"):
      return CANDIDATES.encode()
    return LEDGER_OK.encode()


class AgentStub:
  """Fake `agent`: records every conversation it is handed."""

  def __init__(self):
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False):
    self.calls.append(list(messages))
    return "summary"

  def user_texts(self):
    # work is one growing list passed to every call, so later snapshots repeat
    # earlier user messages; dedupe by object identity, not content (identical
    # gate rounds legitimately produce identical texts)
    seen, out = set(), []
    for call in self.calls:
      for message in call:
        if message.get("role") == "user":
          marker = id(message)
          if marker not in seen:
            seen.add(marker)
            out.append(str(message.get("content", "")))
    return out


def run_case(instruction, register_on=True, **session_kwargs):
  """Reloads harness with REGISTER set, runs solve(), returns (session, stub)."""
  os.environ["REGISTER"] = "1" if register_on else "0"
  os.environ["LEDGER"] = "1"
  import harness  # noqa: PLC0415

  importlib.reload(harness)
  stub = AgentStub()
  harness.agent = stub
  session = GateSession(instruction, **session_kwargs)
  summary = asyncio.run(harness.solve(session))
  assert summary, summary
  return session, stub


def main():
  fix_marker = "does not yet account for"

  session, stub = run_case(REGISTER_TASK)
  assert session.doc_execs == 1, session.doc_execs
  assert session.reg_execs == 3, session.reg_execs  # 1 + one per fix round
  assert session.pkg_execs == 3, session.pkg_execs
  # the evaluator-side timeout must match the inner `timeout 300` for the
  # document sweep and the register check (the exec default is 120 s)
  for marker in ("PLEDOCS", "PLEREG"):
    timeouts = [
        t for c, t in zip(session.exec_commands, session.exec_timeouts)
        if marker in c
    ]
    assert timeouts and all(t == 300 for t in timeouts), (
        marker, list(zip(session.exec_commands, session.exec_timeouts)))
  assert not any(fix_marker in t for t in stub.user_texts())
  assert any("Register-first rules" in t for t in stub.user_texts()), (
      "worker must receive the register-first rules")
  assert any("Governing documents" in t for t in stub.user_texts())
  assert any("DO_NOT_CITE" in t for t in stub.user_texts())
  assert any("Candidate requirement lines" in t for t in stub.user_texts())
  assert any(
      "register: rows=4 docs_cited=2 docs_uncited=0 dead_cited=0" in line
      for line in session.logs
  ), session.logs
  assert any("package: expected=1 missing=0" in line
             for line in session.logs), session.logs

  session, stub = run_case(
      REGISTER_TASK, register_result=register_out(["docs/DC-99_memo.docx"])
  )
  texts = [t for t in stub.user_texts() if fix_marker in t]
  assert len(texts) == 1, len(texts)  # at most one register round per run
  assert "docs/DC-99_memo.docx" in texts[0], texts[0]
  assert "membrane shall be at least" in texts[0], texts[0]
  assert any(
      "docs_uncited=1" in line and "docs_cited=1" in line
      for line in session.logs
  ), session.logs

  # uncited documents are listed with the most limit lines first
  session, stub = run_case(
      REGISTER_TASK,
      register_result=register_out(
          ["docs/criteria.md", "docs/DC-99_memo.docx"]
      ),
  )
  texts = [t for t in stub.user_texts() if fix_marker in t]
  assert len(texts) == 1, len(texts)
  assert texts[0].index("docs/DC-99_memo.docx") < texts[0].index(
      "docs/criteria.md"
  ), texts[0]

  # dead citations are quoted as rows, not as a list of dead documents
  dead_rows = (
      "3 | DC-02_Mechanical_Rev0 | legacy maximum deflection clause",
      "7 | old-standard-v1 | superseded wind limit",
  )
  session, stub = run_case(
      REGISTER_TASK,
      register_result=register_out([], dead_cited=2, dead_rows=dead_rows),
  )
  texts = [t for t in stub.user_texts() if fix_marker in t]
  assert len(texts) == 1, len(texts)
  assert all(row in texts[0] for row in dead_rows), texts[0]
  assert "docs/archive-notes.txt" not in texts[0], texts[0]
  assert any("dead_cited=2" in line for line in session.logs), session.logs

  session, stub = run_case("Deliver a feasibility study as `summary.pdf`.")
  assert session.doc_execs == 0, session.doc_execs
  assert session.reg_execs == 0, session.reg_execs
  assert not any(line.startswith("register:") for line in session.logs), (
      session.logs)
  assert not any("Register-first rules" in t for t in stub.user_texts())

  session, stub = run_case(REGISTER_TASK, register_on=False)
  assert session.exec_count == 3, session.exec_count  # D6 gate execs only
  assert session.doc_execs == 0 and session.reg_execs == 0
  assert session.pkg_execs == 0, session.pkg_execs
  assert not any("Register-first rules" in t for t in stub.user_texts())

  session, stub = run_case(REGISTER_TASK, scan_raised=True)
  assert any("register: doc scan failed" in line for line in session.logs), (
      session.logs)
  assert session.reg_execs == 0, session.reg_execs
  assert not any(fix_marker in t for t in stub.user_texts())

  print("register checks: 5/5 passed")


if __name__ == "__main__":
  main()
