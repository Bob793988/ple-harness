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

"""Reasoning-effort defaults per kit 40357c9 (docs/models.md).

Gemini 4 Neon, Gemini 4 Hydrogen and Gemini Helium accept and default to
xhigh; the other Gemini models stay at high; Claude-style models get max.
REASONING_EFFORT always overrides the default.
"""

import importlib
import os
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


class _FakeClient:
  def __init__(self, **kwargs):
    pass


sys.modules.setdefault(
    "openai", types.SimpleNamespace(AsyncOpenAI=_FakeClient)
)

CASES = [
    ("google-cloud/gemini-4-neon", None, "xhigh"),
    ("google-cloud/gemini-4-hydrogen", None, "xhigh"),
    ("google-cloud/gemini-helium", None, "xhigh"),
    ("google-cloud/gemini-4-argon", None, "high"),
    ("google-cloud/gemini-4-carbon", None, "high"),
    ("google-cloud/gemini-3.8-flash", None, "high"),
    ("google-cloud/claude-opus-5-5", None, "max"),
    ("google-cloud/gemini-4-neon", "low", "low"),
    ("google-cloud/claude-opus-5-5", "high", "high"),
]


def main():
  for model, override, expected in CASES:
    os.environ["MODEL_NAME"] = model
    if override is None:
      os.environ.pop("REASONING_EFFORT", None)
    else:
      os.environ["REASONING_EFFORT"] = override
    import harness  # noqa: PLC0415

    importlib.reload(harness)
    assert harness.EFFORT == expected, (model, override, harness.EFFORT)
  print(f"effort checks: {len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
  main()
