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

"""Unit-style checks for solve()'s guard and the D10-B token budget.

Runs without the real dependencies: `openai` is stubbed because harness.py
builds its client at import time, and the fake session stands in for
`taskbridge.Session`.

Cases (solve guard):
1. crash before the first model reply -> the exception propagates (the run
   counts as not started and the evaluator retries it),
2. crash after a model reply, no summary yet -> a file-listing summary,
3. crash after a model reply with a summary recorded -> that summary,
4. crash before a model reply with a summary recorded -> still propagates.

Cases (token budget, D10-B):
5. prompt + completion tokens counted per session; crossing 70% logs once,
6. a running non-final step gets the wrap-up message over the budget,
7. a final step (FINALIZE) never gets the wrap-up message.
"""

import asyncio
import importlib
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

  async def usage(self, *args):
    pass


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

  token_budget_checks()


def token_budget_checks():
  """D10-B: per-session token counting, wrap-up over budget, FINALIZE free."""
  os.environ["TOKEN_BUDGET"] = "1000"
  importlib.reload(harness)
  try:
    assert harness.RETRY_WAITS == (5, 15, 30, 60, 120, 300, 600, 900)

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

    class Completions:
      def __init__(self):
        self.calls = []

      async def create(self, **kwargs):
        # snapshot: the caller keeps mutating the shared messages list
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return Reply()

    completions = Completions()
    harness.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=completions))
    session = FakeSession()
    messages = [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "task"},
    ]

    async def run():
      # 1: under budget; 2: crosses 70% -> wrap-up; 3: final wraps too
      # (D10 integration fix 3); 4: FINALIZE's 0.9 share still free
      await harness.agent(session, messages, harness.TOOLS, 60)
      await harness.agent(session, messages, harness.TOOLS, 60)
      # a runaway worker's main step runs with final=True: it wraps up too
      session.token_used = 700
      await harness.agent(
          session, messages, harness.TOOLS, 60, final=True)
      # a fresh list, like the real FINALIZE conversation
      final_messages = [
          {"role": "system", "content": "system prompt"},
          {"role": "user", "content": "task"},
      ]
      await harness.agent(
          session, final_messages, harness.TOOLS, 60, final=True,
          budget_share=0.9)

    asyncio.run(run())
    # three calls, prompt + completion each: 60 + 40 = 100 per call
    assert session.token_used == 900, session.token_used
    budgets = [
        line for line in session.logs if line.startswith("budget:")]
    assert budgets == ["budget: tokens=700 share=0.70"], budgets
    assert len(completions.calls) == 4, len(completions.calls)
    second = completions.calls[1]
    assert not any(
        "Time is up for this step" in str(m.get("content", ""))
        for m in second["messages"]), second["messages"][-1]
    assert second["tool_choice"] == "auto", second["tool_choice"]
    third = completions.calls[2]
    assert any(
        "Time is up for this step" in str(m.get("content", ""))
        for m in third["messages"]), third["messages"][-1]
    assert third["tool_choice"] == "none", third["tool_choice"]
    final = completions.calls[3]
    assert not any(
        "Time is up for this step" in str(m.get("content", ""))
        for m in final["messages"]), final["messages"][-1]
    assert final["tool_choice"] == "auto", final["tool_choice"]
    print("token budget: 4/4 checks passed")
  finally:
    os.environ.pop("TOKEN_BUDGET", None)
    importlib.reload(harness)


if __name__ == "__main__":
  main()
