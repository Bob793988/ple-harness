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

"""D14 S2: replays the stored runs and prices COMPACT in money, not tokens.

    python3 scripts/replay_compact.py [artifacts_dir]

READ-ONLY. For every `artifacts/<task>/trajectory.json` it rebuilds the
conversation the harness would have held (system + user, then one
assistant turn and its tool results per agent step), then simulates the
run twice: once as it happened (append-only, full prefix cache) and once
with `COMPACT=1`, calling the harness's own `compact_prompt` before each
simulated model call.

Token counts are estimated at four characters per token and calibrated
per run against the real usage the gateway reported
(`final_metrics.total_prompt_tokens` / `total_completion_tokens`), so
the money numbers scale to what the run actually spent. The cache is
prefix-based: a call reads the whole previous prompt from cache, except
after a rewrite, where only the messages before the first rewritten one
still hit the cache and the rest is billed as full-price input — the
tokens that lose their cache at each rewrite cost the input rate, as the
directive requires.

Prices are Kaggle's, USD per 1M tokens: input 0.375, cached 0.0375,
output 1.875. A saving below 15% is reported as below the drop bar.
"""

import json
import pathlib
import sys
import types

import os

os.environ.setdefault("MODEL_NAME", "replay-model")
os.environ["COMPACT"] = "1"
sys.modules.setdefault("openai", types.SimpleNamespace(
    AsyncOpenAI=lambda **k: None,
    APIError=type("APIError", (Exception,), {}),
))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import harness  # noqa: E402, PLC0415

# USD per 1M tokens: input, cached, output (the directive's price table)
PRICES = (0.375, 0.0375, 1.875)
# the system prompt travels in every prompt; the stored trajectories do
# not record it, so a fixed realistic size stands in for it (chars)
SYSTEM_CHARS = 8000


def rebuild(steps):
  """Rebuilds the harness conversation from a trajectory's steps.

  Args:
    steps: The trajectory's `steps` list.

  Returns:
    A list of per-call snapshots: each holds the message list as it stood
    just before the model call and the estimated output tokens of the
    reply.
  """
  messages = [
      {"role": "system", "content": "S" * SYSTEM_CHARS},
  ]
  calls = []
  for step in steps:
    if not isinstance(step, dict):
      continue
    source = step.get("source")
    if source == "user":
      messages.append({
          "role": "user", "content": str(step.get("message") or ""),
      })
    elif source == "agent":
      reply = str(step.get("message") or "")
      tool_calls = step.get("tool_calls") or []
      calls.append({
          "messages": [dict(m) for m in messages],
          "output": (len(reply) + len(json.dumps(tool_calls, default=str))
                     ) // 4,
      })
      messages.append({
          "role": "assistant", "content": reply,
          "tool_calls": [{"id": c.get("tool_call_id"), "type": "function",
                          "function": {"name": c.get("function_name"),
                                       "arguments": json.dumps(
                                           c.get("arguments") or {})}}
                         for c in tool_calls if isinstance(c, dict)],
      })
      for result in (step.get("observation") or {}).get("results") or []:
        if isinstance(result, dict):
          messages.append({
              "role": "tool",
              "tool_call_id": result.get("source_call_id"),
              "content": str(result.get("content") or ""),
          })
  return calls


def simulate(calls, compact):
  """Simulates one run's calls and returns calibrated input to money.

  Args:
    calls: The per-call snapshots from `rebuild`.
    compact: Whether the simulated harness runs with COMPACT=1.

  Returns:
    A dict with `rewrites`, `prompt_est` and `out_est` totals (estimator
    units, for calibration), and `fresh`, `cached` token totals in the
    same units.
  """
  harness._COMPACT_STATE.clear()
  fresh = cached = prompt_est = out_est = 0
  rewrites = 0
  prev = 0
  for call in calls:
    messages = [dict(m) for m in call["messages"]]
    first = None
    if compact:
      first = harness.compact_prompt(messages)
      if first is not None:
        rewrites += 1
    size = harness.prompt_estimate(messages)
    prompt_est += size
    out_est += call["output"]
    if first is not None:
      hit = harness.prompt_estimate(messages[:first])
    else:
      hit = prev
    fresh += max(0, size - hit)
    cached += hit
    prev = size
  return {"rewrites": rewrites, "prompt_est": prompt_est,
          "out_est": out_est, "fresh": fresh, "cached": cached}


def money(fresh, cached, out, scale_in, scale_out):
  """Prices calibrated token counts in USD.

  Args:
    fresh: Estimated fresh (full-price) input tokens.
    cached: Estimated cached input tokens.
    out: Estimated output tokens.
    scale_in: Real/estimated ratio for prompt tokens.
    scale_out: Real/estimated ratio for output tokens.

  Returns:
    The cost in USD.
  """
  return (
      fresh * scale_in * PRICES[0]
      + cached * scale_in * PRICES[1]
      + out * scale_out * PRICES[2]
  ) / 1e6


def main() -> int:
  root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "artifacts")
  rows = []
  for path in sorted(root.glob("*/trajectory.json")):
    try:
      data = json.loads(path.read_text(errors="replace"))
    except (OSError, ValueError):
      continue
    steps = data.get("steps") if isinstance(data, dict) else None
    metrics = data.get("final_metrics") if isinstance(data, dict) else {}
    if not isinstance(steps, list) or not isinstance(metrics, dict):
      continue
    calls = rebuild(steps)
    if not calls:
      continue
    base = simulate(calls, compact=False)
    comp = simulate(calls, compact=True)
    if not base["prompt_est"] or not base["out_est"]:
      continue
    scale_in = (metrics.get("total_prompt_tokens") or 0) / base["prompt_est"]
    scale_out = (
        (metrics.get("total_completion_tokens") or 0) / base["out_est"]
    )
    before = money(base["fresh"], base["cached"], base["out_est"],
                   scale_in, scale_out)
    after = money(comp["fresh"], comp["cached"], comp["out_est"],
                  scale_in, scale_out)
    saving = (before - after) / before if before else 0.0
    rows.append({
        "task": path.parent.name, "calls": len(calls),
        "rewrites": comp["rewrites"], "before": before, "after": after,
        "saving": saving,
    })
  if not rows:
    print("no stored runs found under", root)
    return 1
  print(f"COMPACT replay — threshold {harness.COMPACT_THRESHOLD} est tokens,"
        f" keep {harness.COMPACT_KEEP}+{harness.COMPACT_KEEP} chars,"
        f" last {harness.COMPACT_ROUNDS} rounds untouched")
  print()
  print("task | calls | rewrites | cost before | cost after | saving")
  print("-" * 78)
  total_b = total_a = 0.0
  for row in rows:
    total_b += row["before"]
    total_a += row["after"]
    print(f"{row['task']} | {row['calls']} | {row['rewrites']} |"
          f" ${row['before']:.4f} | ${row['after']:.4f} |"
          f" {row['saving'] * 100:.1f}%")
  print("-" * 78)
  print(f"total | | {sum(r['rewrites'] for r in rows)} |"
        f" ${total_b:.4f} | ${total_a:.4f} |"
        f" {(total_b - total_a) / total_b * 100:.1f}%")
  mean = sum(r["saving"] for r in rows) / len(rows)
  print(f"mean saving per task: {mean * 100:.1f}%")
  if mean < 0.15:
    print("BELOW THE 15% BAR — recommend dropping COMPACT")
  else:
    print("at or above the 15% bar")
  return 0


if __name__ == "__main__":
  sys.exit(main())
