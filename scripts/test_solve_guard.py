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

"""Unit-style check: solve() ends in a summary only after a model reply.

Runs without the real dependencies: `openai` is stubbed because harness.py
builds its client at import time, and the fake session stands in for
`taskbridge.Session`.

Cases:
1. crash before the first model reply -> the exception propagates (the run
   counts as not started and the evaluator retries it),
2. crash after a model reply, no summary yet -> a file-listing summary,
3. crash after a model reply with a summary recorded -> that summary,
4. crash before a model reply with a summary recorded -> still propagates.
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


sys.modules.setdefault(
    "openai", types.SimpleNamespace(AsyncOpenAI=_FakeClient)
)

import harness  # noqa: E402


class FakeSession:
  """Records logs and stands in for `taskbridge.Session`."""

  def __init__(self, files="deliverables/study.xlsx", final="", replied=False):
    self.instruction = "task"
    self.workdir = "/task"
    self.final_message = final
    self.got_model_reply = replied
    self.files = files
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    return {"exit_code": 0, "output": self.files}


def crashes(agent, session, replied):
  """Patches harness.agent to raise, optionally marking a model reply first."""

  async def boom(*args, **kwargs):
    if replied:
      session.got_model_reply = True
    raise RuntimeError("agent exploded")

  harness.agent = boom
  try:
    return asyncio.run(harness.solve(session)), None
  except RuntimeError as exc:
    return None, exc
  finally:
    harness.agent = agent


def main():
  original = harness.agent

  summary, exc = crashes(original, FakeSession(), replied=False)
  assert summary is None and exc is not None, (summary, exc)

  summary, exc = crashes(original, FakeSession(), replied=True)
  assert exc is None and "RuntimeError" in summary, (summary, exc)
  assert "deliverables/study.xlsx" in summary, summary

  session = FakeSession(final="worker summary before the crash")
  summary, exc = crashes(original, session, True)
  assert exc is None and summary == "worker summary before the crash", summary
  assert any("harness error" in line for line in session.logs), session.logs

  summary, exc = crashes(
      original, FakeSession(final="summary without a model reply"), False
  )
  assert summary is None and exc is not None, (summary, exc)

  print("solve guard: 4/4 checks passed")


if __name__ == "__main__":
  main()
