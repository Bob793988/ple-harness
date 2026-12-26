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

"""Unit tests for the S2 one-shot context compaction (COMPACT)."""

import importlib.util
import json
import os
import pathlib
import sys
import types

os.environ.setdefault("MODEL_NAME", "test-model")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.modules.setdefault("openai", types.SimpleNamespace(
    AsyncOpenAI=lambda **k: None,
    APIError=type("APIError", (Exception,), {}),
))

import harness  # noqa: E402, PLC0415

D14_READY = hasattr(harness, "compact_prompt")

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def conversation(content_fn, rounds=15, per_round=3):
  """Builds a conversation over the compaction threshold."""
  messages = [
      {"role": "system", "content": "S" * 4000},
      {"role": "user", "content": "U" * 8000},
  ]
  for r in range(rounds):
    messages.append({
        "role": "assistant", "content": "",
        "tool_calls": [{"id": str(r), "type": "function",
                        "function": {"name": "exec", "arguments": "{}"}}],
    })
    for k in range(per_round):
      messages.append({
          "role": "tool", "tool_call_id": f"{r}-{k}",
          "content": content_fn(r, k),
      })
  return messages


def main():
  check("COMPACT defaults off", getattr(harness, "COMPACT", None) is False)

  if not D14_READY:
    check("compaction exists", False)
  else:
    # threshold gate and one-shot re-arm
    messages = conversation(lambda r, k: "x" * 6000 + f" u-{r}-{k}")
    before = harness.prompt_estimate(messages)
    check("small conversation is below the threshold",
          harness.prompt_estimate(conversation(
              lambda r, k: "x", rounds=3, per_round=1))
          < harness.COMPACT_THRESHOLD)
    first = harness.compact_prompt(messages)
    check("large conversation is rewritten", first is not None
          and first > 0)
    after = harness.prompt_estimate(messages)
    check("the rewrite cuts the prompt", after < before)
    check("the marker tells how to get the text back",
          "read the file again" in messages[3]["content"])
    check("head and tail are kept",
          messages[3]["content"].startswith("x" * 50)
          and messages[3]["content"].endswith("u-0-0"))
    check("one-shot: no second rewrite while armed-off",
          harness.compact_prompt(messages) is None)
    harness._COMPACT_STATE[id(messages)]["armed"] = False
    small = [{"role": "system", "content": "s"},
             {"role": "user", "content": "u"}]
    harness.compact_prompt(small)
    check("dipping below the threshold re-arms",
          harness._COMPACT_STATE[id(small)]["armed"] is True)

    # never-touch rules
    gate = conversation(
        lambda r, k: ("GATE gate: round=1 " + "z" * 9000)
        if (r, k) == (3, 1) else "z" * 6000)
    harness.compact_prompt(gate)
    gate_index = 14 + 2
    check("a result holding a gate message is untouched",
          gate[gate_index]["content"].startswith("GATE"))
    check("system, user and assistant text untouched",
          gate[0]["content"] == "S" * 4000
          and gate[1]["content"] == "U" * 8000
          and all(m["content"] == "" for m in gate
                  if m["role"] == "assistant"))
    check("tool call ids untouched",
          [m["tool_call_id"] for m in gate if m["role"] == "tool"]
          == [f"{r}-{k}" for r in range(15) for k in range(3)])
    recent = gate[-3:]
    check("the last 10 rounds are untouched",
          all(len(m["content"]) == 6000 for m in recent))

    # duplicates: keep the newest, point the older ones at it
    dups = conversation(
        lambda r, k: ("same text " * 700) if k == 0
        else (f"unique {r}-{k} " * 500))
    harness.compact_prompt(dups)
    dup_indices = [3 + 4 * r for r in range(15)]
    check("older duplicates carry the pointer",
          dups[dup_indices[0]]["content"].startswith(
              "[... this tool result"))
    check("the newest duplicate is kept",
          dups[dup_indices[4]]["content"].startswith("same text"))
    check("unique results are untouched",
          dups[4]["content"].startswith("unique"))

    # a rewrite that saves under 5% is refused
    fat = conversation(lambda r, k: "w" * 6000, rounds=15, per_round=1)
    fat_state = harness._COMPACT_STATE.setdefault(id(fat), {"armed": True})
    fat_state["armed"] = True
    # everything after the last-10-rounds cutoff is identical; only 5 old
    # results are compactable and each keeps 2000 chars, so the cut is
    # small relative to a padded prompt
    for m in list(fat[:2]):
      m["content"] = m["content"] + "P" * 400000
    check("a rewrite saving under 5% is refused",
          harness.compact_prompt(fat) is None)

    # image contents (non-string tool content) are never touched
    images = conversation(lambda r, k: "i" * 6000)
    images[3]["content"] = [{"type": "image_url",
                             "image_url": {"url": "data:image/png;base64,x"}}]
    harness.compact_prompt(images)
    check("image contents untouched",
          isinstance(images[3]["content"], list))

  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(f"{'PASS' if ok else 'FAIL'}: {name}")
  print(f"\ncompact checks: {len(RESULTS) - len(failed)}/{len(RESULTS)}"
        " passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
