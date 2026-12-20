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

"""Unit-style check: solve() ends in a summary even when the harness raises.

Runs without the real dependencies: `openai` is stubbed because harness.py
builds its client at import time, and the fake session stands in for
`taskbridge.Session`.
"""

import asyncio
import os
import pathlib
import sys
import types

os.environ.setdefault("MODEL_NAME", "test-model")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


class _FakeClient:
  def __init__(self, **kwargs):
    pass


sys.modules.setdefault("openai", types.SimpleNamespace(AsyncOpenAI=_FakeClient))

import harness  # noqa: E402


class FakeSession:
  """Records logs and stands in for `taskbridge.Session`."""

  def __init__(self, files="deliverables/study.xlsx", final=""):
    self.instruction = "task"
    self.workdir = "/task"
    self.final_message = final
    self.files = files
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    return {"exit_code": 0, "output": self.files}


async def main():
  original = harness.agent

  async def boom(*args, **kwargs):
    raise RuntimeError("planner exploded")

  harness.agent = boom
  try:
    summary = await harness.solve(FakeSession())
  finally:
    harness.agent = original
  assert "RuntimeError" in summary, summary
  assert "deliverables/study.xlsx" in summary, summary

  session = FakeSession(final="worker summary before the crash")
  summary = await harness.solve(session)
  assert summary == "worker summary before the crash", summary
  assert any("harness error" in line for line in session.logs), session.logs
  print("solve guard: 2/2 checks passed")


asyncio.run(main())
