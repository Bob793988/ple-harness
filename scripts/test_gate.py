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

"""Unit-style checks for the D6 hard-constraint gate in harness.solve().

Cases:
1. ledger check exits 0 -> the run continues, no gate fix message,
2. check exits 1 -> the worker receives the failing rows,
3. check script missing -> the worker is asked to create it,
4. LEDGER=0 -> no gate exec call at all, verifier sees the old summary view,
5. empty ledger (prints [], exits 0) -> no gate round.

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
EMPTY_RESULT = {"exit_code": 0, "output": "[]"}


class GateSession:
  """Fake `taskbridge.Session` with a canned gate-check result."""

  def __init__(self, exec_result):
    self.instruction = "task"
    self.workdir = "/task"
    self.final_message = ""
    self.exec_result = exec_result
    self.exec_count = 0
    self.exec_commands = []
    self.exec_timeouts = []
    self.token_used = 0
    self.logs = []
    self._time = None

  def time_left(self):
    return self._time

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_count += 1
    self.exec_commands.append(command)
    self.exec_timeouts.append(timeout_sec)
    return dict(self.exec_result)

  async def read_file(self, path):
    return self.exec_result["output"].encode()


class AgentStub:
  """Fake `agent`: records every conversation it is handed."""

  def __init__(self):
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False, budget_share=0.7):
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


def run_case(ledger_on, exec_result, tokens=None, time_left=None):
  """Reloads harness with LEDGER set, runs solve(), returns (session, stub)."""
  os.environ["LEDGER"] = "1" if ledger_on else "0"
  import harness  # noqa: PLC0415

  importlib.reload(harness)
  stub = AgentStub()
  harness.agent = stub
  session = GateSession(exec_result)
  if tokens is not None:
    session.token_used = tokens
  if time_left is not None:
    session._time = time_left
  summary = asyncio.run(harness.solve(session))
  assert summary, summary
  return session, stub


def main():
  gate_fix_marker = "The hard-constraint gate FAILED"
  gate_missing_marker = "could not run"

  session, stub = run_case(True, OK_RESULT)
  assert session.exec_count >= 1, "gate check never ran"
  assert session.exec_count == 3, session.exec_count  # 1 + one per fix round
  assert any("timeout 300" in c for c in session.exec_commands), (
      session.exec_commands)
  # the evaluator-side timeout must match the inner `timeout 300`, which the
  # exec default of 120 s would otherwise override
  assert all(
      t == 300
      for c, t in zip(session.exec_commands, session.exec_timeouts)
      if "check_ledger.py" in c
  ), list(zip(session.exec_commands, session.exec_timeouts))
  assert not any(gate_fix_marker in t for t in stub.user_texts())
  assert any("Hard-limit ledger" in t for t in stub.user_texts()), (
      "verifier must see the ledger, not the summary")

  session, stub = run_case(True, FAIL_RESULT)
  assert session.exec_count == 3, session.exec_count  # capped at GATE_ROUNDS
  gate_texts = [t for t in stub.user_texts() if gate_fix_marker in t]
  assert len(gate_texts) == 3, len(gate_texts)
  assert all("ratio" in t and "120" in t for t in gate_texts), gate_texts[0]
  assert any("gate: round=1 rows=1 fail=1 missing=0" in line
             for line in session.logs), session.logs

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

  session, stub = run_case(True, EMPTY_RESULT)
  assert session.exec_count == 3, session.exec_count  # 1 + one per fix round
  assert not any(gate_fix_marker in t for t in stub.user_texts()), (
      "an empty ledger must not trigger a gate round")
  assert not any(gate_missing_marker in t for t in stub.user_texts())

  # D10-B margin: a passing gate with an analysis row over MARGIN triggers
  # exactly one redesign round naming the row
  margin_result = {"exit_code": 0, "output": json.dumps([
      {"id": "L1", "demand": 90, "limit": 100, "ratio": 0.9, "pass": True,
       "demand_source": "analysis"}])}
  session, stub = run_case(True, margin_result)
  assert any("gate: margin_rows=1" in line for line in session.logs), (
      session.logs)
  margin_texts = [
      t for t in stub.user_texts() if "required design margin" in t]
  assert len(margin_texts) == 1, margin_texts
  assert "L1" in margin_texts[0] and "0.85" in margin_texts[0], margin_texts[0]

  # "given" rows never get a margin round
  given_result = {"exit_code": 0, "output": json.dumps([
      {"id": "L1", "demand": 90, "limit": 100, "ratio": 0.9, "pass": True,
       "demand_source": "given"}])}
  session, stub = run_case(True, given_result)
  assert any("gate: margin_rows=0" in line for line in session.logs)
  assert not any(
      "required design margin" in t for t in stub.user_texts())

  # margin is code now: the prose left both prompts, the ledger asks for
  # demand_source and the evaluate.py division
  session, stub = run_case(True, OK_RESULT)
  import harness as harness_module
  assert "demand_source" in harness_module.WORKER_LEDGER
  assert 'divide every "analysis" ratio in it by 0.85' in (
      harness_module.WORKER_LEDGER)
  assert "re-analysed on cases you are not shown" not in (
      harness_module.WORKER_LEDGER)
  assert "re-analysed on cases you are not shown" not in harness_module.GATE_FIX
  assert harness_module.RETRY_WAITS == (5, 15, 30, 60, 120, 300, 600, 900)

  # D10-B token guard: above 70% no optional step starts, FINALIZE still runs
  session, stub = run_case(
      True, OK_RESULT, tokens=80_000_000, time_left=10_000)
  assert not any(
      "required design margin" in t for t in stub.user_texts()), (
      "the margin round is an optional step")
  assert not any(
      "A reviewer checked your files" in t for t in stub.user_texts()), (
      "verifier fix rounds are optional steps")
  assert any(line.startswith("finalize:") for line in session.logs), (
      session.logs)

  print("gate checks: 5/5 passed")


if __name__ == "__main__":
  main()
