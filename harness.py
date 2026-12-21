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

"""Plan-work-verify harness running three specialized agent roles per task.

1. The planner inspects the task's files and writes a plan describing each
   deliverable, its path and format, and how to verify it.
2. The worker executes the task using the plan; its answer becomes the final
   message.
3. The verifier starts with a fresh conversation containing only the task, the
   plan, and the worker's summary. It inspects the deliverables and replies
   `PASS` or lists specific gaps, which are sent back to the worker for up to
   `MAX_FIX_ROUNDS` rounds while sufficient time remains.

The planner and verifier receive only `bash` and `read_file` and are instructed
not to modify any files.
"""

import asyncio
import json
import os
import re

import openai
import taskbridge

MODEL = os.environ["MODEL_NAME"]
# The model's highest reasoning level: max for Claude, GLM, GPT-6 and
# DeepSeek-V4, high for the others (Gemini refuses max). REASONING_EFFORT
# overrides it.
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
)
# a fix round wraps up this long before the time limit, and a wrap-up call may
# take as long
WRAP_UP_SEC = 240
WRAP_UP = {
    "role": "user",
    "content": "Time is up for this step. Stop and reply with your answer.",
}
RESULT_CHARS = 20_000  # a longer tool result loses its middle
# Seconds between retries once the SDK's own quick retries are exhausted.
RETRY_WAITS = (5, 15, 30, 60, 120)
# How endpoints word a 400 saying the conversation no longer fits the context
# window: Claude, OpenAI and vLLM, Gemini, xAI.
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
CUT_KEEP = 1000  # characters a tool result keeps once the context is full
# times in a row an empty or cut-off reply gets a "continue" before the run
# stops
MAX_NUDGES = 3
# lower it for a small context window
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
# Claude caches a prompt prefix only when marked with cache_control. Each call
# marks the system prompt and the latest message (using 2 of Claude's 4 cache
# breakpoints) so each turn reads the prior conversation from cache. Other
# providers cache automatically without markers.
CACHE_MARK = "claude" in MODEL.lower()
# the planner wraps up once it has used this share of the task's time
PLAN_SHARE = 0.1
# the worker wraps up when this share is left, to keep time for checking and
# fixing
CHECK_SHARE = 0.25
# a check or a fix round starts only with this long to work before its own
# wrap-up
MIN_STEP_SEC = 120
MAX_FIX_ROUNDS = 2
# Hard-constraint gate (D6): the worker keeps a ledger of the task's hard
# limits plus a script that recomputes each demand from the deliverables; the
# harness runs the script itself and routes failures into redesign rounds.
# LEDGER=0 restores the pre-gate behavior exactly (ablation switch).
LEDGER = os.environ.get("LEDGER", "1") == "1"
GATE_ROUNDS = 3
LEDGER_DIR = "/tmp/ple"

FINALIZE = """FINAL CHECK BEFORE TIME RUNS OUT. Compare what the task requires with what you have written so far. If any required deliverable is still missing, incomplete, or not at its exact required path, write the best complete version you can of it now. If every deliverable is already complete and in place, reply with the single word DONE and nothing else; otherwise reply with a one-line list of the paths you wrote."""

# The evaluator sets OPENAI_BASE_URL and OPENAI_API_KEY for every model.
# The SDK handles quick retries; recover() handles longer backoffs. Because
# calls are non-streaming, a max-effort response can take over 15 minutes
# before any bytes arrive, so the timeout matches the egress proxy's 30-minute
# idle limit.
client = openai.AsyncOpenAI(max_retries=5, timeout=1800)

PLANNER = """You plan an engineering task that another engineer will carry out in a Linux container with no internet \
access. Inspect the task's files with your tools (bash starts in {workdir}), but do not create or change any file. \
Then reply with the plan: each deliverable with its exact path and format, what it must contain, the data and method \
to use, and how to check it."""

WORKER = """You are an expert engineer working on a task in a Linux container with no internet access. Your tools \
act inside it, and bash starts in {workdir}. A plan for the task follows it; use it, and correct it where the files \
show it is wrong. Compute with code, not by hand; run the calculation, do not estimate. Keep one consistent unit \
system across every calculation, and state the units next to each number. When a value comes from a table or a code \
clause, quote the clause identifier you used. If the task ships an example, template, or worked-example file (such as docs/example.ifc), open it first and mirror its conventions exactly - valid 22-character base64 GlobalIds, entity structure, property sets, units - instead of inventing your own. Write each deliverable as a plain file at the exact path the task names, \
relative to the workdir (for example files/study.xlsx); never tuck a deliverable into an archive or a folder you \
invented (output/, submission/) unless the task explicitly says so - the grader reads the unzipped file at the named \
path - then open each deliverable again to check it. Write a first complete draft of every deliverable early in the \
step, then refine it in place: files already written are graded even if the run ends unexpectedly. When you are done, reply without calling a tool: a short summary of each \
deliverable, where it is, and the key results."""

VERIFIER = """You check an engineer's work on a task in a Linux container. You get the task, the plan, and the \
engineer's summary of what was delivered. Open every deliverable with your tools (bash starts in {workdir}) and check \
it against the task: the path, the format, every part the task asks for, and the key numbers, recomputed with code, \
not by hand. Check the task's hard safety and feasibility requirements first: the scoring zeroes an
entire item when a single one of them is violated, so any violation is an immediate FAIL naming the
violated requirement or clause, and the other gaps matter only once every hard requirement holds.
Check specifically for the mistakes engineers most often make: unit conversions (all lengths, forces, \
pressures and loads in one consistent unit system), values copied from the wrong table row or code clause, arithmetic \
slips, and deliverables left unfinished, left at a path other than the one the task names (including wrapped inside a zip or an output folder the engineer invented), or in the wrong format. Do not create or change any file in the workspace. If the deliverable is a script, or the task says a script will be run to produce the outputs, first copy the delivered files into a scratch folder under /tmp/selfcheck and run the script there exactly as the task specifies (fresh working directory, the task's exact command and arguments), then require exit code 0 and every output file the task names to exist; the script must create its own output folders and derive paths from its arguments, never assume pre-existing folders such as output/. A script that crashes or leaves an output missing is a FAIL - check this first, it is the most common fatal gap. If the deliverable is an IFC file, open it with ifcopenshell during your check and require: open succeeds; every GlobalId attribute matches ^[0-9A-Za-z_$]{22}$ (readable names like 'rel_st_BRM' are fatal schema violations); no required attribute left as $ where the schema requires a value (e.g. IfcCartesianPointList2D.CoordList); and run ifcopenshell.validate.validate(f, json_logger(), express_rules=True) - if _pytest is missing in the environment, do the GlobalId and required-attribute checks manually instead and say so. Any error is a FAIL; report the error count. If everything \
holds, reply with the single word PASS and nothing else. Otherwise reply with a numbered list of the gaps, each \
specific enough to fix: the file, the location, the wrong value, and the correct one."""


WORKER_LEDGER = WORKER + (" Before designing, create /tmp/ple/ledger.json: one"
    " row for every hard limit the task files impose (any shall, must not"
    " exceed, max, min, capacity, or code check), each row with id, source"
    " (file plus clause or page), kind (max|min|eq|check), limit, units. Then"
    " create /tmp/ple/check_ledger.py, which recomputes each row's demand from"
    " the deliverable files themselves - parse them, never hand-type a number -"
    " and prints a JSON array of rows {id, demand, limit, ratio, pass}, exiting"
    " 1 when any row fails or cannot be computed and 0 otherwise. Keep both"
    " files under /tmp/ple and never inside a deliverable path. Redesign until"
    " every ratio is <= 1; never relax a limit; cite the clause you satisfy."
    " If the task has no hard numeric limits, write an empty list and a check"
    " script that prints [] and exits 0. Candidate limit sentences extracted"
    " from the task files are listed after the plan: account for every numbered"
    " candidate in ledger.json - a hard limit gets a row that carries"
    ' "candidate": <number>; a candidate that is not a hard limit gets the row'
    ' {"candidate": <number>, "not_hard": "<reason>"}.')

GATE_UNACCOUNTED = """The hard-constraint gate found candidate limit sentences from the task files that the ledger does not account for. For every numbered candidate listed below, add to /tmp/ple/ledger.json either a hard-limit row that carries "candidate": <number>, or a row {"candidate": <number>, "not_hard": "<reason>"} when it is not a hard limit. Do not delete existing rows; never relax a limit. Then re-run /tmp/ple/check_ledger.py and make it pass. Reply with the complete updated summary of all deliverables, in the same format as your previous summary."""

GATE_PACKAGE = """The hard-constraint gate found deliverable files that the task names but the delivery is missing. Create every missing file listed below at the exact path the task names (inside the delivery archive when the task requires one), with complete content - never an empty placeholder. Then re-run /tmp/ple/check_ledger.py and make it pass. Reply with the complete updated summary of all deliverables, in the same format as your previous summary."""

# Deterministic recall scan (D7): extracts the task files' limit-language
# sentences into /tmp/ple/candidates.txt, one "file:line: sentence" per row,
# deduped, capped at 200. Runs before the worker so the ledger must account
# for every numbered candidate.
CANDIDATE_SCAN = """import os,re,shutil,subprocess
os.makedirs("/tmp/ple",exist_ok=True)
exts=(".md",".txt",".csv",".json",".yaml",".yml",".py")
kw=re.compile(r"shall|must|maximum|minimum|not exceed|at least|no more than|no less than|limit|capacity|<=|>=|≤|≥",re.I)
rows=[]
seen=set()
def scan_text(name,text):
    for i,line in enumerate(text.splitlines(),1):
        line=line.strip()
        if len(line)<8 or not kw.search(line):
            continue
        key=(name,line[:200])
        if key in seen:
            continue
        seen.add(key)
        rows.append(f"{name}:{i}: {line[:300]}")
pdf=shutil.which("pdftotext")
for root,dirs,files in os.walk("."):
    dirs[:]=sorted(d for d in dirs if not d.startswith("."))
    for f in sorted(files):
        p=os.path.join(root,f)
        try:
            if os.path.getsize(p)>2000000:
                continue
            if f.lower().endswith(exts):
                with open(p,encoding="utf-8",errors="replace") as h:
                    scan_text(p.lstrip("./"),h.read())
            elif pdf and f.lower().endswith(".pdf"):
                r=subprocess.run([pdf,p,"-"],capture_output=True,timeout=60)
                scan_text(p.lstrip("./"),r.stdout.decode("utf-8","replace"))
        except Exception:
            pass
rows=rows[:200]
with open("/tmp/ple/candidates.txt","w",encoding="utf-8") as h:
    h.write("\\n".join(rows)+("\\n" if rows else ""))
print("CANDIDATES_TOTAL=%d"%len(rows))
print("\\n".join(rows))
"""

# Deterministic package check (D7): lists the workdir tree plus every zip's
# contents and reports which expected deliverable filenames are absent. The
# expected names arrive in PLE_EXPECTED (shell-safe characters only).
PACKAGE_SCAN = """import json,os,zipfile
expected=json.loads(os.environ.get("PLE_EXPECTED","[]"))
avail=set()
for root,dirs,files in os.walk("."):
    dirs[:]=[d for d in dirs if not d.startswith(".")]
    for f in files:
        rel=os.path.join(root,f)
        avail.add(f)
        avail.add(rel.lstrip("./"))
        if not f.lower().endswith(".zip"):
            continue
        try:
            z=zipfile.ZipFile(rel)
        except Exception:
            continue
        with z:
            for n in z.namelist():
                avail.add(os.path.basename(n))
                avail.add(n)
missing=[e for e in expected if e not in avail and os.path.basename(e) not in avail]
print("PKG_MISSING="+json.dumps(missing))
"""

EXPECTED_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*\.[A-Za-z0-9]{1,8}$")
FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.[A-Za-z0-9]{1,8}")
DELIVERABLE_LINE = re.compile(r"\\b(zip|submission|deliverable)s?\\b", re.I)

VERIFIER_AUDIT = """You audit whether an engineer's deliverables are complete and feasible. You get the task, the engineer's hard-limit ledger (/tmp/ple/ledger.json), and the latest ledger-check output - never the engineer's summary. Do not trust the ledger's own pass column: recompute. With your tools (bash starts in {workdir}): Job 1 - read the task's source files and list every hard limit they impose (shall / must not exceed / max / min / capacity / code check); any limit MISSING from the ledger is a FAIL; name it with its file and clause. Job 2 - packaging: list the contents of every delivered archive (e.g. unzip -l) and delivery folder, and compare against every file, path, format and field name the task statement requires; any missing or misnamed file, or a wrong format, is a FAIL. Then open each deliverable and audit its key numbers: recompute them from the source files, do not estimate. Any error is a FAIL; report the error count. If everything holds, reply with the single word PASS and nothing else. Otherwise reply with a numbered list of the gaps, each specific enough to fix: the file, the location, the wrong value, and the correct one."""

GATE_FIX = """The hard-constraint gate FAILED: at least one ratio exceeds its limit, or a row could not be computed. Redesign the deliverables until every ratio is <= 1; do not relax a limit; cite the clause each redesign satisfies. Update /tmp/ple/ledger.json and /tmp/ple/check_ledger.py if the design changed, re-run the check script. Reply with the complete updated summary of all deliverables, in the same format as your previous summary."""

GATE_MISSING = """The hard-constraint gate could not run: /tmp/ple/check_ledger.py is missing or cannot execute. Create /tmp/ple/ledger.json (every hard limit in the task files - shall / must not exceed / max / min / capacity / code check - one row each with id, source clause, kind, limit, units) and /tmp/ple/check_ledger.py (recomputes each demand from the deliverable files, prints a JSON array of {id, demand, limit, ratio, pass}, exits 1 on any failure or uncomputable row, prints [] and exits 0 when the task has no hard numeric limits). Run it, make it pass. Reply with the complete updated summary of all deliverables, in the same format as your previous summary."""


def expected_deliverables(task):
  """Extracts deliverable filenames the task statement names.

  Deterministic and generic: backticked names carrying an extension, plus
  bare filenames on lines that mention zip, submission or deliverable.
  Filtered to shell-safe characters so the list can travel through the
  package-check command line.

  Args:
    task: The task instruction text.

  Returns:
    A list of unique filename strings, at most 50.
  """
  names = []
  for match in re.finditer(r"`([^`\n]+)`", task):
    name = match.group(1).strip()
    if EXPECTED_SAFE.match(name) and name not in names:
      names.append(name)
  for line in task.splitlines():
    if DELIVERABLE_LINE.search(line):
      for match in FILENAME.finditer(line):
        name = match.group(0)
        if EXPECTED_SAFE.match(name) and name not in names:
          names.append(name)
  return names[:50]


def tool(name, description, **params):
  """Builds an OpenAI function-tool definition dictionary.

  Args:
    name: Tool function name.
    description: Human-readable tool description.
    **params: Parameter names mapped to their JSON Schema type strings.

  Returns:
    An OpenAI function-tool specification dictionary.
  """
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": {k: {"type": v} for k, v in params.items()},
              "required": list(params),
          },
      },
  }


TOOLS = [
    tool(
        "bash",
        "Run a bash command (120 s limit) and return its exit code and output.",
        command="string",
    ),
    tool("read_file", "Read a text file.", path="string"),
    tool(
        "write_file",
        "Create or overwrite a file; parent folders are created.",
        path="string",
        content="string",
    ),
]
READ_ONLY = TOOLS[:2]


def clip(text):
  """Truncates `text` in the middle if it exceeds `RESULT_CHARS` characters.

  Args:
    text: Tool output string to clip.

  Returns:
    The original string if within `RESULT_CHARS`, or a middle-truncated string.
  """
  if len(text) <= RESULT_CHARS:
    return text
  half = RESULT_CHARS // 2
  return (
      f"{text[:half]}\n[... {len(text) - RESULT_CHARS} characters cut"
      f" ...]\n{text[-half:]}"
  )


def marked(messages):
  """Returns the messages a model call sends.

  For Claude, this is a copy whose system prompt and newest message carry
  `cache_control`. The stored conversation stays as it is, so each turn marks
  its own newest message.

  Args:
    messages: The conversation so far, in OpenAI chat format.

  Returns:
    `messages` itself for other models, or the marked copy for Claude.
  """
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


async def run_tool(session, fn):
  """Executes a single tool call in the task container and returns its output.

  Rewrites `fn["arguments"]` as canonical JSON (or `"{}"` if invalid) so the
  conversation history remains valid for strict endpoints. Any tool failure is
  returned as an error string for the model.

  Args:
    session: Active `taskbridge.Session` connected to the task container.
    fn: Function-call dictionary containing `name` and `arguments`.

  Returns:
    The clipped tool output or error string to send back to the model.
  """
  name = fn["name"]
  try:
    args = json.loads(fn["arguments"] or "{}")
    if not isinstance(args, dict):
      raise TypeError("not a JSON object")
    fn["arguments"] = json.dumps(args, allow_nan=False)
  except (TypeError, ValueError) as exc:
    fn["arguments"] = "{}"
    return (
        f"error: the arguments are not a JSON object ({exc}); send the call"
        " again"
    )
  try:
    if name == "bash":
      result = await session.exec(args["command"])
      return clip(f"exit code {result['exit_code']}\n{result['output']}")
    if name == "read_file":
      return clip(
          (await session.read_file(args["path"])).decode("utf-8", "replace")
      )
    if name == "write_file":
      return (
          f"wrote {await session.write_file(args['path'], args['content'])}"
          f" bytes to {args['path']}"
      )
    return f"error: there is no tool named {name}"
  # ValueError: content with an unpaired surrogate
  except (taskbridge.TaskError, KeyError, ValueError) as exc:
    return f"error: {type(exc).__name__}: {exc}"


async def recover(session, messages, exc, waits, until):
  """Handles a failed model call and returns whether to retry.

  On a 400 context-overflow error, shortens the oldest tool results. On a rate
  limit, server error, or connection drop, sleeps for the next interval in
  `RETRY_WAITS` (capped at the step's wrap-up deadline). Errors are logged
  rather than added to the conversation.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, shortened in place when the context is full.
    exc: The `openai.APIError` the call raised.
    waits: Iterator over the remaining intervals in `RETRY_WAITS`.
    until: Seconds before the time limit at which the step wraps up.

  Returns:
    `True` to retry the call, `False` to re-raise.
  """
  status = getattr(exc, "status_code", None)  # None: no HTTP answer
  if status == 400 and CONTEXT_FULL.search(str(exc)):
    return await shorten(session, messages)
  wait = next(waits, None)
  if wait is None or not (
      status is None or status in (408, 409, 429) or status >= 500
  ):
    return False
  left = session.time_left()
  if left is not None and left > until:
    wait = min(wait, left - until)
  await session.log(
      f"model call failed ({str(exc)[:200]}); again in {wait:.0f} s"
  )
  await asyncio.sleep(wait)
  return True


async def shorten(session, messages):
  """Truncates the older half of long tool results to `CUT_KEEP` characters.

  Repeated calls truncate progressively newer results. Claude's thinking blocks
  are kept intact because each block's signature is self-contained and Claude
  rejects tool loops if the latest assistant turn loses its thinking block.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: The conversation, modified in place.

  Returns:
    Whether any tool result was truncated.
  """
  long = [
      n
      for n, m in enumerate(messages)
      if m["role"] == "tool" and len(m["content"]) > 2 * CUT_KEEP
  ]
  if not long:
    return False
  cut = long[: max(1, len(long) // 2)]
  for n in cut:
    messages[n]["content"] = (
        messages[n]["content"][:CUT_KEEP]
        + "\n[... cut to save context; run the tool again if needed]"
    )
  await session.log(f"context full: cut {len(cut)} old tool results")
  return True


def conversation(system, session, prompt):
  """Creates the initial `[system, user]` message list for a role.

  Args:
    system: System prompt template containing `{workdir}`.
    session: Active `taskbridge.Session` providing `workdir`.
    prompt: Initial user message content.

  Returns:
    A two-element list of OpenAI chat message dictionaries.
  """
  # replace, not format: the role prompts contain literal braces (a GlobalId
  # regex has {22}) that str.format would read as placeholders and crash on
  return [
      {
          "role": "system",
          "content": system.replace("{workdir}", session.workdir),
      },
      {"role": "user", "content": prompt},
  ]


async def agent(session, messages, tools, until, final=False):
  """Runs the tool-calling loop on `messages` until the model answers.

  Prompts the model to wrap up immediately once fewer than `until` seconds
  remain on the task clock. When `final` is `True`, updates
  `session.final_message` with each non-empty response.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: Mutable conversation history list.
    tools: List of OpenAI tool definitions available to this role.
    until: Remaining task time threshold (in seconds) at which this step wraps
      up.
    final: Whether to record responses in `session.final_message`.

  Returns:
    The final text response produced by this agent step.
  """
  # head: the start of an answer cut off at the output limit
  nudges, head, waits = 0, "", iter(RETRY_WAITS)
  while True:
    left = session.time_left()  # None when the task has no time limit
    wrap_up = left is not None and left < until
    if wrap_up and messages[-1:] != [WRAP_UP]:  # asked once, also on a retry
      messages.append(dict(WRAP_UP))
    # A call still running when the wrap-up starts is stopped. The wrap-up call
    # itself gets at most WRAP_UP_SEC and stops at the time limit; if it takes
    # longer, the step returns head, its answer so far.
    if left is None:
      timeout = None
    elif wrap_up:
      timeout = min(WRAP_UP_SEC, left)
    else:
      timeout = left - until
    try:
      reply = await asyncio.wait_for(
          client.chat.completions.create(
              model=MODEL,
              messages=marked(messages),
              tools=tools,
              tool_choice="none" if wrap_up else "auto",
              reasoning_effort=EFFORT,
              max_completion_tokens=MAX_OUTPUT_TOKENS,
          ),
          timeout,
      )
      # a successful model reply means the run is "started": the graders count
      # a harness error before the first one as not-started, so the guard in
      # solve() re-raises while this flag is unset
      session.got_model_reply = True
    except asyncio.TimeoutError:
      if wrap_up:
        return head
      continue
    except openai.APIError as exc:
      if await recover(session, messages, exc, waits, until):
        continue
      raise
    waits = iter(RETRY_WAITS)
    if reply.usage:
      details = getattr(reply.usage, "prompt_tokens_details", None)
      await session.usage(
          MODEL,
          reply.usage.prompt_tokens,
          reply.usage.completion_tokens,
          getattr(details, "cached_tokens", 0) or 0,
      )
    message, cut = (
        reply.choices[0].message,
        reply.choices[0].finish_reason == "length",
    )
    text = head + (message.content or "")
    if final and text:
      session.final_message = text
    # sent back as returned: Gemini refuses a tool call without its thought
    # signature
    turn = message.model_dump(exclude_none=True)
    if wrap_up or not message.tool_calls:
      turn.pop("tool_calls", None)  # calls made at the wrap-up are not run
      if message.content:
        # a fix round, or the request to go on after a cut-off reply, continues
        # from this answer
        messages.append(turn)
      if wrap_up or (message.content and not cut) or nudges == MAX_NUDGES:
        return text
      nudges, head = nudges + 1, text
      messages.append({
          "role": "user",
          "content": (
              "Your reply was cut off; continue where it stopped."
              if cut
              else "Continue, and finish with your answer."
          ),
      })
      continue
    nudges, head = 0, ""
    messages.append(turn)
    for call in turn["tool_calls"]:
      await session.log(
          f"{call['function']['name']} {call['function']['arguments'][:200]}"
      )
      content = await run_tool(session, call["function"])
      messages.append(
          {"role": "tool", "tool_call_id": call["id"], "content": content}
      )
    if left is not None:
      messages[-1]["content"] += (
          f"\n[{int((session.time_left() - until) // 60)} minutes left for this"
          " step]"
      )


async def _solve(session):
  """Executes the planner, worker, and verifier loop for `session`.

  Args:
    session: Active `taskbridge.Session` for the task.

  Returns:
    The final summary message from the worker.
  """
  total = session.time_left()

  def until(share):
    """Computes the remaining seconds when `share` of total task time is left.

    Args:
      share: Fraction of total task time remaining (`0.0` to `1.0`).

    Returns:
      Remaining seconds threshold, or `0` if the task has no time limit.
    """
    return 0 if total is None else total * share

  def time_for(wrap_up):
    """Checks whether at least `MIN_STEP_SEC` remains before `wrap_up`.

    Args:
      wrap_up: Remaining seconds threshold at which the next step wraps up.

    Returns:
      `True` if there is no deadline or at least `MIN_STEP_SEC` before
      `wrap_up`.
    """
    left = session.time_left()
    return left is None or left - wrap_up >= MIN_STEP_SEC

  task = session.instruction
  plan = await agent(
      session,
      conversation(PLANNER, session, task),
      READ_ONLY,
      until(1 - PLAN_SHARE),
  )
  await session.log(f"plan: {plan[:1000]}")
  # Deterministic recall extraction (D7): the task files' limit-language
  # sentences, which the ledger must account for row by row. A failed
  # extraction degrades to the D6 behavior, never crashes the run.
  candidates_text = ""
  cand_total = 0
  expected = expected_deliverables(task) if LEDGER else []
  if LEDGER:
    try:
      scan = await session.exec(
          f"timeout 300 python3 - <<'PLESCAN'\n{CANDIDATE_SCAN}\nPLESCAN"
      )
      scan_out = str(scan.get("output", ""))
      total_match = re.search(r"CANDIDATES_TOTAL=(\d+)", scan_out)
      if total_match:
        cand_total = int(total_match.group(1))
        candidates_text = scan_out[total_match.end() :].strip("\n")
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"candidates: extraction failed: {type(exc).__name__}")
  work = conversation(
      WORKER_LEDGER if LEDGER else WORKER, session, f"{task}\n\n## Plan\n{plan}"
  )
  if candidates_text:
    work[-1]["content"] += (
        "\n\n## Candidate limit sentences (account for every numbered"
        f" candidate)\n{candidates_text}"
    )
  summary = await agent(session, work, TOOLS, until(CHECK_SHARE), final=True)
  gate_rounds = 0
  gate_detail = "(not run)"
  candidates_lines = candidates_text.splitlines()

  async def run_gate() -> None:
    """Runs the ledger check; on a failure routes one gate redesign round.

    The gate is deterministic harness code, not a model verdict: it reads the
    check script's exit code, never trusts the model's account of it. A
    crashed check is a failure, never a crash of the run. On top of the
    script it adds two deterministic checks: recall accounting (every
    extracted candidate must carry "candidate" in a ledger row) and the
    package check (every filename the task names must exist in the tree or
    inside a delivered zip).

    Args:
      None. Mutates `summary`, `gate_rounds`, `gate_detail` (nonlocal).
    """
    nonlocal summary, gate_detail, gate_rounds
    if not LEDGER or gate_rounds >= GATE_ROUNDS:
      return
    gate_rounds += 1
    try:
      result = await session.exec(
          f"timeout 300 python3 {LEDGER_DIR}/check_ledger.py"
      )
    except Exception as exc:  # pylint: disable=broad-except
      result = {"exit_code": 1, "output": f"the gate check crashed: {exc}"}
    code = result.get("exit_code")
    out = str(result.get("output", ""))
    if code == 124:
      out = f"check_ledger.py timed out\n{out}"
    gate_detail = out[-2000:]
    rows = fail = missing = "?"
    pos = out.rfind("[")
    while pos != -1:
      try:
        parsed = json.loads(out[pos : out.rfind("]", pos) + 1])
      except ValueError:
        parsed = None
      if isinstance(parsed, list) and parsed:
        rows = len(parsed)
        fail = sum(
            1 for row in parsed
            if isinstance(row, dict) and row.get("pass") is not True
        )
        missing = sum(
            1 for row in parsed
            if isinstance(row, dict) and row.get("demand") is None
        )
        break
      pos = out.rfind("[", 0, pos)
    # Recall accounting: every extracted candidate must appear in the ledger,
    # as a hard row carrying "candidate" or a {"not_hard": reason} row. An
    # unreadable ledger accounts for nothing.
    unaccounted = []
    if cand_total:
      try:
        raw = (
            await session.read_file(f"{LEDGER_DIR}/ledger.json")
        ).decode("utf-8", "replace")
        covered = set()
        for entry in json.loads(raw):
          if isinstance(entry, dict) and isinstance(
              entry.get("candidate"), int
          ):
            covered.add(entry["candidate"])
        unaccounted = [
            n for n in range(1, cand_total + 1) if n not in covered
        ]
      except Exception:  # pylint: disable=broad-except
        unaccounted = list(range(1, cand_total + 1))
    # Package check: every filename the task names must exist in the tree or
    # inside a delivered zip. An unreadable listing fails safe on the next
    # round only through the script or accounting checks.
    pkg_missing = []
    if expected:
      try:
        listing = await session.exec(
            f"PLE_EXPECTED='{json.dumps(expected)}' timeout 120 python3 -"
            f" <<'PLEPKG'\n{PACKAGE_SCAN}\nPLEPKG"
        )
        pkg_out = str(listing.get("output", ""))
        mark = pkg_out.rfind("PKG_MISSING=")
        if mark != -1:
          parsed = json.loads(pkg_out[mark + len("PKG_MISSING=") :].strip())
          if isinstance(parsed, list):
            pkg_missing = [str(name) for name in parsed]
      except Exception:  # pylint: disable=broad-except
        pass
    await session.log(
        f"gate: round={gate_rounds} rows={rows} fail={fail} missing={missing}"
        f" unaccounted={len(unaccounted)} pkg_missing={len(pkg_missing)}"
    )
    if code == 0 and not unaccounted and not pkg_missing:
      return
    if not time_for(until(CHECK_SHARE / 2)):
      return
    if code == 2 or "can't open file" in out or "No such file" in out:
      message = GATE_MISSING
    else:
      parts = []
      if code != 0:
        parts.append(f"{GATE_FIX}\n\nCheck output:\n{gate_detail}")
      if unaccounted:
        listed = "\n".join(
            f"candidate {n}: {candidates_lines[n - 1]}"
            if n <= len(candidates_lines) else f"candidate {n}: (unknown)"
            for n in unaccounted
        )
        parts.append(f"{GATE_UNACCOUNTED}\n\nUnaccounted candidates:\n{listed}")
      if pkg_missing:
        parts.append(
            f"{GATE_PACKAGE}\n\nMissing deliverable files:\n"
            + "\n".join(pkg_missing)
        )
      message = "\n\n".join(parts) if parts else GATE_FIX
    work.append({"role": "user", "content": message})
    # Final-message protection: graders read final_message.md, so a short or
    # empty gate-round reply must never overwrite a real summary
    reply = (
        await agent(session, work, TOOLS, until(CHECK_SHARE / 2), final=True)
    )
    if reply and len(reply) > 200:
      summary = reply

  await run_gate()
  for _ in range(MAX_FIX_ROUNDS):
    if not time_for(until(CHECK_SHARE / 2)):
      break
    if LEDGER:
      try:
        ledger = (
            await session.read_file(f"{LEDGER_DIR}/ledger.json")
        ).decode("utf-8", "replace")[:6000]
      except Exception as exc:  # pylint: disable=broad-except
        ledger = f"(ledger.json missing: {type(exc).__name__})"
      review = (
          f"## Task\n{task}\n\n## Hard-limit ledger\n{ledger}\n\n"
          f"## Latest ledger check output\n{gate_detail}"
      )
      verifier_prompt = VERIFIER_AUDIT
    else:
      review = (
          f"## Task\n{task}\n\n## Plan\n{plan}\n\n## The engineer's"
          f" summary\n{summary}"
      )
      verifier_prompt = VERIFIER
    verdict = await agent(
        session,
        conversation(verifier_prompt, session, review),
        READ_ONLY,
        until(CHECK_SHARE / 2),
    )
    await session.log(f"verifier: {verdict[:1000]}")
    # PASS alone in any letter case (Markdown emphasis and a full stop aside),
    # or an empty reply, names no gaps
    if verdict.strip("*_. \r\n\t").upper() in ("", "PASS") or not time_for(
        WRAP_UP_SEC
    ):
      break
    work.append({
        "role": "user",
        "content": (
            "A reviewer checked your files and found these"
            f" gaps:\n{verdict}\n\nFix them, then reply with your updated"
            " summary."
        ),
    })
    summary = (
        await agent(session, work, TOOLS, WRAP_UP_SEC, final=True) or summary
    )
    await run_gate()
  if total is not None and time_for(WRAP_UP_SEC):
    work.append({"role": "user", "content": FINALIZE})
    finalize = await agent(session, work, TOOLS, WRAP_UP_SEC, final=True)
    await session.log(f"finalize: {finalize[:500]}")
    summary = finalize or summary
  return summary or session.final_message


async def solve(session):
  """Runs `_solve`, turning any harness error into a final summary.

  The graders read the final message even when the run dies early, so a crash
  must still end in `done`: the summary recorded so far, or, when nothing was
  summarized yet, the deliverable files that exist in the workspace.

  Args:
    session: Active `taskbridge.Session` for the task.

  Returns:
    The best available final summary.
  """
  try:
    return await _solve(session)
  except Exception as exc:  # pylint: disable=broad-except
    # before any model reply the run counts as not started and the evaluator
    # retries it: let the error propagate instead of ending it as done
    if not getattr(session, "got_model_reply", False):
      raise
    await session.log(f"harness error: {type(exc).__name__}: {exc}")
    summary = session.final_message
    if not summary:
      try:
        listing = await session.exec(
            "find . -type f -not -path './.git/*' 2>/dev/null | head -100"
        )
        files = str(listing.get("output", "")).strip()
      except Exception:  # pylint: disable=broad-except
        files = ""
      summary = (
          f"(run stopped early: {type(exc).__name__}: {exc})\n"
          f"Deliverable files present in the workspace:\n{files}"
      )
    return summary
