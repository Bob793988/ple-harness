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

"""Free-tier probe: which sponsored google-cloud Gemini ids are callable
through the AI Studio key in `~/.plekey2`.

D1-D, no eval runs. One models-list call, then exactly one tiny tool-calling
request per match. Writes `dev-results/model_probe.md`.

Run on the machine holding the key:

    python3 scripts/model_probe.py
"""

import json
import pathlib
import urllib.error
import urllib.request

BASE = "https://generativelanguage.googleapis.com/v1beta"
KEY_FILE = pathlib.Path.home() / ".plekey2"
OUT = pathlib.Path("dev-results/model_probe.md")
# The sponsored list from docs/models.md (google-cloud/<id>, Gemini family).
SPONSORED = [
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.1-pro-preview",
]

BASH_TOOL = {
    "type": "function",
    "function": {
        "name": "bash",
        "description": "Run a bash command and return its output.",
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
}


def request(path, key, payload=None):
  """Sends one API request and returns (status, body, ratelimit notes)."""
  url = f"{BASE}{path}"
  headers = {"Content-Type": "application/json"}
  if payload is None:
    # native endpoint: the key goes in the x-goog-api-key header
    headers["x-goog-api-key"] = key
  else:
    # OpenAI-compatible endpoint: the key goes in the Authorization header
    headers["Authorization"] = f"Bearer {key}"
  data = None
  if payload is not None:
    data = json.dumps(payload).encode()
  req = urllib.request.Request(url, data=data, headers=headers)
  try:
    with urllib.request.urlopen(req, timeout=240) as res:
      return res.status, json.loads(res.read()), ""
  except urllib.error.HTTPError as exc:
    body = exc.read().decode("utf-8", "replace")
    note = ""
    try:
      details = json.loads(body).get("error", {}).get("details", [])
      quotas = [
          d.get("quotaLimit", "") or d.get("QuotaLimit", "")
          for d in details
          if "quota" in json.dumps(d).lower()
      ]
      note = "; ".join(str(q) for q in quotas if q)[:200]
    except (ValueError, AttributeError):
      pass
    return exc.code, body, note
  except (urllib.error.URLError, TimeoutError, OSError) as exc:
    # HTTPError is caught above; this is a timeout, reset or DNS failure
    return "ERR", f"network: {type(exc).__name__}: {str(exc)[:200]}", ""


def main() -> int:
  key = KEY_FILE.read_text().strip()
  status, body, _ = request("/models?pageSize=1000", key)
  if status != 200:
    print(f"models list failed: HTTP {status}: {str(body)[:300]}")
    return 1
  gemini_ids = sorted(
      m["name"].removeprefix("models/")
      for m in body.get("models", [])
      if "gemini" in m.get("name", "")
  )
  rows = []
  for sponsored in SPONSORED:
    # exact id, or the family's -latest/-suffix alias, on the free tier
    matches = [m for m in gemini_ids if m == sponsored]
    if not matches:
      matches = [
          m for m in gemini_ids
          if m.split("-latest")[0] == sponsored.split("-preview")[0]
      ]
    if not matches:
      rows.append((sponsored, "-", "no AI Studio equivalent listed", "", ""))
      continue
    model = matches[0]
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": "Call the bash tool with `ls /app`.",
        }],
        "tools": [BASH_TOOL],
        "max_tokens": 2000,
        "reasoning_effort": "low",
    }
    code, body2, note = request(
        "/openai/chat/completions", key, payload
    )
    called = (
        isinstance(body2, dict)
        and bool(body2.get("choices", [{}])[0].get("message", {}).get(
            "tool_calls"
        ))
    )
    rows.append((
        sponsored,
        model,
        f"HTTP {code}, tool_call={'yes' if called else 'no'}",
        note or "-",
        body2 if not isinstance(body2, dict) else "",
    ))

  lines = [
      "# Free-tier model probe (D1-D)",
      "",
      f"Key file: `~/.plekey2`; endpoint `{BASE}`. One models-list call,",
      "then one tiny tool-calling request per match. No eval run.",
      "",
      f"AI Studio models containing 'gemini': {len(gemini_ids)}",
      "",
      "| sponsored id (docs/models.md) | AI Studio id used | tool-call probe |"
      " free-tier rate limit | note |",
      "|---|---|---|---|---|",
  ]
  for sponsored, model, probe, note, raw in rows:
    lines.append(f"| {sponsored} | {model} | {probe} | {note} | {raw} |")
  lines += ["", "<!-- full AI Studio gemini id list -->", ""]
  lines += [f"- {m}" for m in gemini_ids]
  OUT.write_text("\n".join(lines) + "\n")
  print(f"wrote {OUT}")
  for row in rows:
    print(" | ".join(str(c) for c in row[:4]))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
