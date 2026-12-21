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

"""Unit-style checks for the D6/D7 gate in harness.solve().

Cases:
1. ledger check exits 0, candidates accounted, package complete -> the run
   continues, no gate fix message,
2. candidates unaccounted in the ledger -> the worker receives the numbered
   candidates,
3. an expected deliverable filename missing -> the worker is asked to create
   it,
4. check exits 1 -> the worker receives the failing rows,
5. check script missing -> the worker is asked to create it,
6. LEDGER=0 -> no gate exec call at all, verifier sees the old summary view,
7. empty candidate list and no expected filenames -> no recall or package
   gate round.

Runs without real dependencies: `openai` is stubbed, the agent loop and the
session are fakes. harness.py is reloaded per case because LEDGER is read at
import time.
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
FAIL_RESULT = {
    "exit_code": 1,
    "output": '[{"id": "L1", "demand": 120, "limit": 100, "ratio": 1.2,'
              ' "pass": false}]',
}
MISSING_RESULT = {
    "exit_code": 2,
    "output": "python3: can't open file"
              " '/tmp/ple/check_ledger.py': No such file or directory",
}
CANDIDATES_OK = (
    "CANDIDATES_TOTAL=2\n"
    "docs/spec.md:3: The beam shall not exceed 100 kN.\n"
    "docs/spec.md:9: Deflection must be at most L/250."
)
CANDIDATES_EMPTY = "CANDIDATES_TOTAL=0\n"
LEDGER_COVERED = json.dumps([
    {
        "id": "L1",
        "candidate": 1,
        "demand": 90,
        "limit": 100,
        "ratio": 0.9,
        "pass": True,
    },
    {
        "id": "L2",
        "candidate": 2,
        "demand": 1,
        "limit": 1,
        "ratio": 1.0,
        "pass": True,
    },
])
LEDGER_UNCOVERED = json.dumps([
    {"id": "L1", "demand": 90, "limit": 100, "ratio": 0.9, "pass": True},
])
NAMED_TASK = "`report.pdf` and `data.csv` must be delivered as one zip."


class GateSession:
  """Fake `taskbridge.Session` with canned gate, scan and package results."""

  def __init__(
      self,
      gate_result,
      instruction="task",
      cand_out=CANDIDATES_OK,
      pkg_missing=(),
      ledger_content=LEDGER_COVERED,
  ):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.gate_result = gate_result
    self.cand_out = cand_out
    self.pkg_missing = list(pkg_missing)
    self.ledger_content = ledger_content
    self.exec_count = 0
    self.gate_execs = 0
    self.scan_execs = 0
    self.pkg_execs = 0
    self.exec_commands = []
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_count += 1
    self.exec_commands.append(command)
    if "check_ledger.py" in command:
      self.gate_execs += 1
      return dict(self.gate_result)
    if "PLESCAN" in command:
      self.scan_execs += 1
      return {"exit_code": 0, "output": self.cand_out}
    self.pkg_execs += 1
    return {
        "exit_code": 0,
        "output": "PKG_MISSING=" + json.dumps(self.pkg_missing),
    }

  async def read_file(self, path):
    return self.ledger_content.encode()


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


def run_case(
    ledger_on,
    gate_result,
    instruction="task",
    cand_out=CANDIDATES_OK,
    pkg_missing=(),
    ledger_content=LEDGER_COVERED,
):
  """Reloads harness with LEDGER set, runs solve(), returns (session, stub)."""
  os.environ["LEDGER"] = "1" if ledger_on else "0"
  import harness  # noqa: PLC0415

  importlib.reload(harness)
  stub = AgentStub()
  harness.agent = stub
  session = GateSession(
      gate_result,
      instruction=instruction,
      cand_out=cand_out,
      pkg_missing=pkg_missing,
      ledger_content=ledger_content,
  )
  summary = asyncio.run(harness.solve(session))
  assert summary, summary
  return session, stub


def main():
  gate_fix_marker = "The hard-constraint gate FAILED"
  gate_missing_marker = "could not run"
  unaccounted_marker = "does not account for"
  package_marker = "the delivery is missing"

  session, stub = run_case(True, OK_RESULT, instruction=NAMED_TASK)
  assert session.scan_execs == 1, session.scan_execs
  assert session.gate_execs == 3, session.gate_execs  # 1 + one per fix round
  assert session.pkg_execs == 3, session.pkg_execs
  assert any("timeout 300" in c for c in session.exec_commands), (
      session.exec_commands)
  assert any("PLE_EXPECTED=" in c for c in session.exec_commands)
  assert not any(gate_fix_marker in t for t in stub.user_texts())
  assert any("Hard-limit ledger" in t for t in stub.user_texts()), (
      "verifier must see the ledger, not the summary")
  assert any("Candidate limit sentences" in t for t in stub.user_texts()), (
      "the worker must receive the numbered candidates")
  assert any(
      "unaccounted=0" in line and "pkg_missing=0" in line
      for line in session.logs
  ), session.logs

  session, stub = run_case(True, OK_RESULT, ledger_content=LEDGER_UNCOVERED)
  texts = [t for t in stub.user_texts() if unaccounted_marker in t]
  assert len(texts) == 3, len(texts)
  assert all("candidate 2" in t for t in texts), texts[0]
  assert any("unaccounted=2" in line for line in session.logs), session.logs
  assert session.pkg_execs == 0, session.pkg_execs  # no expected names

  session, stub = run_case(
      True, OK_RESULT, instruction=NAMED_TASK, pkg_missing=["report.pdf"]
  )
  texts = [t for t in stub.user_texts() if package_marker in t]
  assert len(texts) == 3, len(texts)
  assert all("report.pdf" in t for t in texts), texts[0]
  assert any("pkg_missing=1" in line for line in session.logs), session.logs

  session, stub = run_case(True, FAIL_RESULT)
  assert session.gate_execs == 3, session.gate_execs  # capped at GATE_ROUNDS
  gate_texts = [t for t in stub.user_texts() if gate_fix_marker in t]
  assert len(gate_texts) == 3, len(gate_texts)
  assert all("ratio" in t and "120" in t for t in gate_texts), gate_texts[0]
  assert any(
      "gate: round=1 rows=1 fail=1 missing=0" in line
      and "unaccounted=0" in line
      for line in session.logs
  ), session.logs

  session, stub = run_case(True, MISSING_RESULT)
  gate_texts = [t for t in stub.user_texts() if gate_missing_marker in t]
  assert len(gate_texts) == 3, len(gate_texts)
  assert all("check_ledger.py" in t for t in gate_texts)

  session, stub = run_case(False, FAIL_RESULT)
  assert session.exec_count == 0, session.exec_count
  assert not any("gate" in t.lower() and "FAILED" in t
                 for t in stub.user_texts())
  assert any("The engineer's summary" in t for t in stub.user_texts()), (
      "LEDGER=0 must restore the summary-based verifier")

  session, stub = run_case(True, OK_RESULT, cand_out=CANDIDATES_EMPTY)
  assert session.scan_execs == 1, session.scan_execs
  assert session.pkg_execs == 0, session.pkg_execs
  assert session.gate_execs == 3, session.gate_execs
  assert not any(unaccounted_marker in t for t in stub.user_texts()), (
      "an empty candidate list must not trigger a gate round")
  assert not any(gate_missing_marker in t for t in stub.user_texts())

  print("gate checks: 7/7 passed")


if __name__ == "__main__":
  main()
