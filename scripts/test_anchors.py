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

"""Unit-style checks for the D10-C blind anchor check in harness.solve().

Cases:
1. no /tmp/ple/anchors.json -> no blind conversation, no anchors log,
2. the blind prompt never carries the anchor values or basis,
3. blind values agree -> log, no arbiter, no worker message,
4. a conflict -> exactly one arbiter call and one worker fix message,
5. the blind role reads a forbidden path -> reply discarded, no arbiter,
6. ANCHORS=0 -> nothing at all.

Runs without real dependencies: `openai` is stubbed, the agent loop and the
session are fakes. harness.py is reloaded per case because ANCHORS is read
at import time.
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

ANCHORS_FILE = [{"id": "A1", "name": "total applied load", "units": "kN",
                 "case": "wind", "value": 120.0,
                 "basis": [{"factor": 1.4, "clause": "doc.pdf 5.2"}]}]
AGREE_REPLY = json.dumps(
    [{"id": "A1", "value": 120.0, "units": "kN", "method": "sum of loads",
      "basis": [{"factor": 1.4, "clause": "doc.pdf 5.2"}]}]
)
CONFLICT_REPLY = json.dumps(
    [{"id": "A1", "value": 90.0, "units": "kN", "method": "sum of loads",
      "basis": [{"factor": 1.05, "clause": "doc.pdf 5.2"}]}]
)
ARBITER_REPLY = "1. UNRESOLVED"
FIX_REPLY = "fixed the design " + "x" * 250
GATE_OK = {"exit_code": 0, "output": "[]"}


class AnchorSession:
  """Fake `taskbridge.Session` with a canned anchors file."""

  def __init__(self, anchors):
    self.instruction = "task"
    self.workdir = "/task"
    self.final_message = ""
    self.anchors = anchors
    self.exec_commands = []
    self.read_paths = []
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    return dict(GATE_OK)

  async def read_file(self, path):
    self.read_paths.append(path)
    if path == "/tmp/ple/anchors.json":
      if self.anchors is None:
        raise FileNotFoundError(path)
      return json.dumps(self.anchors).encode()
    if path == "/tmp/ple/ledger.json":
      return b"[]"
    raise FileNotFoundError(path)


class AnchorAgentStub:
  """Fake `agent`: routes on the system prompt, records every call."""

  def __init__(self, blind_reply, forbidden=False, arbiter_reply=""):
    self.blind_reply = blind_reply
    self.forbidden = forbidden
    self.arbiter_reply = arbiter_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False):
    system = messages[0]["content"]
    if "cross-check an engineer's model" in system:
      self.calls.append(("blind", session, list(messages)))
      if self.forbidden:
        try:
          await session.exec("cat /tmp/ple/anchors.json")
        except ValueError:
          pass
      return self.blind_reply
    if "arbitrate a disagreement" in system:
      self.calls.append(("arbiter", session, list(messages)))
      return self.arbiter_reply
    last_user = [
        message.get("content", "")
        for message in messages
        if message.get("role") == "user"
    ]
    if last_user and "an arbiter compared both" in last_user[-1]:
      self.calls.append(("fix", session, list(messages)))
      return FIX_REPLY
    self.calls.append(("other", session, list(messages)))
    return "PASS" if "audit whether" in system else "summary"

  def kinds(self, kind):
    return [call for call in self.calls if call[0] == kind]

  def prompt_of(self, kind):
    calls = self.kinds(kind)
    if not calls:
      return ""
    return "\n".join(
        str(message.get("content", ""))
        for message in calls[0][2]
        if message.get("role") != "system"
    )


def run_case(anchors, anchors_on=True, forbidden=False):
  """Reloads harness with ANCHORS set, runs solve(), returns (session, stub)."""
  os.environ["ANCHORS"] = "1" if anchors_on else "0"
  os.environ["LEDGER"] = "1"
  import harness  # noqa: PLC0415

  importlib.reload(harness)
  stub = AnchorAgentStub(
      CONFLICT_REPLY if forbidden else AGREE_REPLY,
      forbidden=forbidden,
      arbiter_reply=ARBITER_REPLY,
  )
  harness.agent = stub
  session = AnchorSession(anchors)
  asyncio.run(harness.solve(session))
  return session, stub


def main():
  session, stub = run_case(None)
  assert not stub.kinds("blind"), "no anchors file must skip the blind call"
  assert not any(line.startswith("anchors:") for line in session.logs), (
      session.logs)

  session, stub = run_case(ANCHORS_FILE)
  assert stub.kinds("blind"), "anchors file must trigger the blind call"
  prompt = stub.prompt_of("blind")
  assert "120" not in prompt and "basis" not in prompt and "1.4" not in prompt, (
      "the blind prompt must not carry the anchor values or basis")
  assert "total applied load" in prompt and "wind" in prompt, prompt

  session, stub = run_case(ANCHORS_FILE)
  assert stub.kinds("blind") and not stub.kinds("arbiter"), stub.calls
  assert not stub.kinds("fix"), stub.calls
  assert any("anchors: n=1 conflicts=0" in line for line in session.logs), (
      session.logs)

  session, stub = run_case(ANCHORS_FILE, forbidden=True)
  assert stub.kinds("blind"), stub.calls
  assert not stub.kinds("arbiter"), "a forbidden read must discard the reply"
  assert any("anchors: discarded" in line for line in session.logs), (
      session.logs)

  os.environ["ANCHORS"] = "1"
  import harness  # noqa: PLC0415

  importlib.reload(harness)
  stub = AnchorAgentStub(CONFLICT_REPLY, arbiter_reply=ARBITER_REPLY)
  harness.agent = stub
  session = AnchorSession(ANCHORS_FILE)
  asyncio.run(harness.solve(session))
  assert len(stub.kinds("arbiter")) == 1, stub.calls
  arbiter_prompt = stub.prompt_of("arbiter")
  assert "120" in arbiter_prompt and "90" in arbiter_prompt, arbiter_prompt
  assert len(stub.kinds("fix")) == 1, stub.calls
  fix_prompt = stub.prompt_of("fix")
  assert "UNRESOLVED" in fix_prompt and "higher of the two demands" in (
      fix_prompt), fix_prompt
  assert any("anchors: n=1 conflicts=1" in line for line in session.logs), (
      session.logs)

  session, stub = run_case(ANCHORS_FILE, anchors_on=False)
  assert not stub.kinds("blind"), "ANCHORS=0 must skip the whole check"
  assert not any(line.startswith("anchors:") for line in session.logs), (
      session.logs)
  assert "/tmp/ple/anchors.json" not in session.read_paths, session.read_paths

  print("anchor checks: 6/6 passed")


if __name__ == "__main__":
  main()
