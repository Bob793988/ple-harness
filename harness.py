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
import base64
import io
import json
import math
import os
import re
import shlex

import openai
import taskbridge

MODEL = os.environ["MODEL_NAME"]
# The model's highest reasoning level: max for Claude, GLM, GPT-6 and
# DeepSeek-V4; xhigh for Gemini 4 Neon/Hydrogen and Gemini Helium (kit
# 40357c9: they accept it, Argon/Carbon stop at high); high for everything
# else. REASONING_EFFORT overrides the default.
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
XHIGH_EFFORT_MODELS = ("gemini-4-neon", "gemini-4-hydrogen", "gemini-helium")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS)
    else "xhigh" if any(m in MODEL.lower() for m in XHIGH_EFFORT_MODELS)
    else "high"
)
# Reasoning-effort step-down on rate limits (D11): after 4 consecutive 429s
# a request steps one level down the ladder - the model's default, then
# high, medium, low (levels at or above the default are skipped) - and after
# every 2 more 429s another step. The lower level holds for the next 10
# requests, then one level up is tried. Only 429s step down; waits are
# unchanged. EFFORT_FALLBACK=0 restores the single-level behavior.
EFFORT_FALLBACK = os.environ.get("EFFORT_FALLBACK", "1") == "1"
EFFORT_ORDER = {"low": 0, "medium": 1, "high": 2, "xhigh": 3, "max": 4}
EFFORT_LADDER = [EFFORT] + [
    level for level in ("high", "medium", "low")
    if EFFORT_ORDER[level] < EFFORT_ORDER.get(EFFORT, 4)
]
# a fix round wraps up this long before the time limit, and a wrap-up call may
# take as long
WRAP_UP_SEC = 240
WRAP_UP = {
    "role": "user",
    "content": "Time is up for this step. Stop and reply with your answer.",
}
RESULT_CHARS = 20_000  # a longer tool result loses its middle
# Seconds between retries once the SDK's own quick retries are exhausted.
RETRY_WAITS = (5, 15, 30, 60, 120, 300, 600, 900)
# Prompt + completion tokens a task may spend; optional steps stop above the
# threshold, a running non-final step wraps up, FINALIZE still runs.
TOKEN_BUDGET = int(os.environ.get("TOKEN_BUDGET", "100000000"))
# How endpoints word a 400 saying the conversation no longer fits the context
# window: Claude, OpenAI and vLLM, Gemini, xAI.
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
CUT_KEEP = 1000  # characters a tool result keeps once the context is full
# S2 (D14): one-shot context compaction, off unless COMPACT=1. When a
# conversation's prompt passes COMPACT_THRESHOLD estimated tokens, old tool
# results are rewritten once; the next rewrite waits for the next crossing.
# Threshold chosen from the stored runs (artifacts/*/trajectory.json):
# per-call prompts peak between ~25k and ~118k estimated tokens with a
# median peak near 70k, so 60k catches the long runs and leaves short
# runs untouched. Few and large rewrites only: each one breaks the cache
# prefix.
COMPACT = os.environ.get("COMPACT", "0") not in ("", "0")
COMPACT_THRESHOLD = 60_000
# characters a compacted tool result keeps at head and tail
COMPACT_KEEP = 1000
# rounds (assistant turns with tool calls) whose results stay untouched
COMPACT_ROUNDS = 10
# a tool result carrying any of these harness gate markers is never
# rewritten (the gates parse them)
COMPACT_GATE_MARKS = (
    "gate:", "review:", "clauses:", "register:", "verifier:", "finalize:",
    "anchors:", "PKG_MISSING=", "REVIEW_VERIFY=", "REVIEW_NUMBERS=",
    "CLAUSE_RESULT=", "REGISTER_ROWS=", "REGISTER_RESULT=",
    "GOVERNING_DOCS", "DO_NOT_CITE", "budget:", "harness error",
)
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
# Register-first feature (D8): document sweep, register-first worker prompt,
# and the register citation gate. REGISTER=0 restores the pre-D8 behavior
# exactly (LEDGER/D6 stays as configured).
REGISTER = os.environ.get("REGISTER", "1") == "1"
REGISTER_ASKED = re.compile(r"\bregister\b|compliance matrix", re.I)
GATE_ROUNDS = 3
LEDGER_DIR = "/tmp/ple"
# Clause coverage gate (D9-B): the register must name every numbered clause
# of every live task document, not merely cite the document (D8's level).
# The scan script ships next to harness.py and is read once at import;
# CLAUSES=0 restores the pre-D9-B behavior (D8's register gate stays as
# configured).
CLAUSES = os.environ.get("CLAUSES", "1") == "1"
try:
  with open(
      os.path.join(
          os.path.dirname(os.path.abspath(__file__)), "clause_gate.py"
      ),
      encoding="utf-8",
  ) as _clause_file:
    CLAUSE_SCAN = _clause_file.read()
except OSError:
  CLAUSE_SCAN = ""
# Byte-exact register copy (D11 review): scan_clauses reports a register
# inside an archive as "path!member", which read_file cannot open, and a
# text round-trip corrupts xlsx. The copy runs inside the container and
# writes the member's bytes out verbatim. Lead-tested script.
REGISTER_COPY = """\
import sys, zipfile
src, base = sys.argv[1], sys.argv[2]
path, _, member = src.partition("!")
data = zipfile.ZipFile(path).read(member) if member else open(path, "rb").read()
out = base + "." + (member or path).rsplit(".", 1)[-1].lower()
open(out, "wb").write(data)
print("REGISTER_COPY=" + out)
"""
# Design margin (D9-B, code since D10-B): the design is re-analysed on cases
# the agent is not shown, so ledger rows whose demand is a model response
# (demand_source "analysis") must keep their ratio at or under MARGIN. The
# gate enforces this in code after a pass; it never applies to the objective.
MARGIN = float(os.environ.get("MARGIN", "0.85"))
# Blind anchor check (D10-C): the worker records analysis quantities with
# their basis in /tmp/ple/anchors.json; a fresh conversation re-derives them
# without seeing the values, and harness code compares. ANCHORS=0 restores
# the pre-D10-C behavior.
ANCHORS = os.environ.get("ANCHORS", "1") == "1"
# relative difference above this percent between the anchor and the blind
# value is a conflict
ANCHOR_TOLERANCE = 15.0
# Reviewer gate (D13-B): a blind reviewer lists checkable claims from the
# written deliverables, harness code verifies each quote against the
# documents, and the worker answers COVERED/FIXED/REJECTED per item.
# Skipped when /tmp/ple/space.json exists (a searched design space has its
# own gates). REVIEW=0 restores the pre-D13-B behavior.
REVIEW = os.environ.get("REVIEW", "1") == "1"
# Harness-run design-space search (D10-A): the worker states the design
# space and the evaluator; harness code runs search_runner.py over them, so
# the objective is optimized by search, not by hand-picked values. The
# runner script ships next to harness.py and is read once at import;
# SEARCH=0 restores the pre-D10-A behavior exactly.
SEARCH = os.environ.get("SEARCH", "1") == "1"
SEARCH_KEYWORD = re.compile(
    r"highest|lowest|maximi[sz]e|minimi[sz]e|optimi|least[- ]cost"
    r"|net savings|economical|installed cost|cost-effective|cheapest"
    r"|(?:lower|lowest|least|minimum) total cost|total project cost",
    re.I,
)
# Images (D13-A): view_image renders drawings, scans and photos into the
# conversation, so the roles read dimensions and small text off the source
# documents instead of trusting text extraction. IMAGES=0 restores the
# text-only tool set.
IMAGES = os.environ.get("IMAGES", "1") == "1"
IMAGE_TYPES = (
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".pdf",
)
IMAGE_SIDE = 2000
IMAGE_JPEG_BYTES = 1_000_000
IMAGE_BUDGET = 12_000_000
IMAGE_DROP = "[image dropped; view it again if needed]"
try:
  with open(
      os.path.join(
          os.path.dirname(os.path.abspath(__file__)), "search_runner.py"
      ),
      encoding="utf-8",
  ) as _search_file:
    SEARCH_RUNNER = _search_file.read()
except OSError:
  SEARCH_RUNNER = ""
SEARCH_WORKER = (
    " If the task or its criteria ask for the best, highest, lowest or"
    " least-cost design, or reward a lower cost, do not pick values by"
    " hand. Write /tmp/ple/evaluate.py with evaluate(problem, x) returning"
    ' {"feasible": bool, "objective": float, "ratios": {limit name:'
    " demand/limit}}, computed from the source data with every hard limit"
    ' included, and /tmp/ple/space.json: {"problems": [{"name", "goal":'
    ' "max" or "min", "variables": [{"name", "options": [...]} or {"name",'
    ' "min", "max", "step"}], "current": {variable: value}}]}. One problem'
    " per independently designed item. Use the whole range the documents"
    " allow: every catalogue model, every option, every count. \"current\""
    " is the delivered design. The harness will search this space."
)
SEARCH_REQUEST = """The harness will search this task's design space, but the two files it needs are missing. Write /tmp/ple/evaluate.py with evaluate(problem, x) returning {"feasible": bool, "objective": float, "ratios": {limit name: demand/limit}}, computed from the source data with every hard limit included, and /tmp/ple/space.json with the design space: {"problems": [{"name", "goal": "max" or "min", "variables": [{"name", "options": [...]} or {"name", "min", "max", "step"}], "current": {variable: value}}]}, one problem per independently designed item, the whole range the documents allow, and "current" set to the delivered design. Then reply with your updated summary. If this task has no design space worth searching, reply with the single line NO_OBJECTIVE."""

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

# Drawings and scans are source documents (D13-A); with IMAGES=0 the tool
# does not exist and the note is not sent.
IMAGE_PROMPT = (
    " Drawings, scans and photos are source documents; look at each one with"
    " view_image, and look at your own rendered drawings before delivering"
    " them."
)
if IMAGES:
  PLANNER += IMAGE_PROMPT

EVIDENCE_RULE = (
    "Before you mark a requirement, screen or test as passed, find the"
    " governing record that proves it. If that record is missing,"
    " incomplete or superseded, or only a non-governing source supports"
    " it, say exactly what is missing and give the status the procedure"
    " prescribes for missing evidence (hold, inconclusive, further"
    " study); never turn missing data into a pass."
)
REASONS_RULE = (
    "Where the task asks for a narrative or design basis, state which"
    " document governs each conflict and why, which alternatives you"
    " rejected and why, and which limit governs with its margin, each"
    " with document and clause."
)

WORKER = """You are an expert engineer working on a task in a Linux container with no internet access. Your tools \
act inside it, and bash starts in {workdir}. A plan for the task follows it; use it, and correct it where the files \
show it is wrong. Compute with code, not by hand; run the calculation, do not estimate. Keep one consistent unit \
system across every calculation, and state the units next to each number. When a value comes from a table or a code \
clause, quote the clause identifier you used. If the task ships an example, template, or worked-example file (such as docs/example.ifc), open it first and mirror its conventions exactly - valid 22-character base64 GlobalIds, entity structure, property sets, units - instead of inventing your own. Write each deliverable as a plain file at the exact path the task names, \
relative to the workdir (for example files/study.xlsx); never tuck a deliverable into an archive or a folder you \
invented (output/, submission/) unless the task explicitly says so - the grader reads the unzipped file at the named \
path - then open each deliverable again to check it. Write a first complete draft of every deliverable early in the \
step, then refine it in place: files already written are graded even if the run ends unexpectedly. When you are done, reply without calling a tool: a short summary of each \
deliverable, where it is, and the key results. """ + EVIDENCE_RULE + " " + REASONS_RULE

if IMAGES:
  WORKER += IMAGE_PROMPT

SCRIPT_CHECK = (
    "If the deliverable is a script, or the task says a script will be run to"
    " produce the outputs, first copy the delivered files into a scratch"
    " folder under /tmp/selfcheck and run the script there exactly as the"
    " task specifies (fresh working directory, the task's exact command and"
    " arguments), then require exit code 0 and every output file the task"
    " names to exist; the script must create its own output folders and"
    " derive paths from its arguments, never assume pre-existing folders"
    " such as output/. A script that crashes or leaves an output missing is"
    " a FAIL - check this first, it is the most common fatal gap."
)
IFC_CHECK = (
    "If the deliverable is an IFC file, open it with ifcopenshell during"
    " your check and require: open succeeds; every GlobalId attribute"
    " matches ^[0-9A-Za-z_$]{22}$ (readable names like 'rel_st_BRM' are"
    " fatal schema violations); no required attribute left as $ where the"
    " schema requires a value (e.g. IfcCartesianPointList2D.CoordList); and"
    " run ifcopenshell.validate.validate(f, json_logger(),"
    " express_rules=True) - if _pytest is missing in the environment, do the"
    " GlobalId and required-attribute checks manually instead and say so."
)

VERIFIER = """You check an engineer's work on a task in a Linux container. You get the task, the plan, and the \
engineer's summary of what was delivered. Open every deliverable with your tools (bash starts in {workdir}) and check \
it against the task: the path, the format, every part the task asks for, and the key numbers, recomputed with code, \
not by hand. Check the task's hard safety and feasibility requirements first: the scoring zeroes an
entire item when a single one of them is violated, so any violation is an immediate FAIL naming the
violated requirement or clause, and the other gaps matter only once every hard requirement holds.
Check specifically for the mistakes engineers most often make: unit conversions (all lengths, forces, \
pressures and loads in one consistent unit system), values copied from the wrong table row or code clause, arithmetic \
slips, and deliverables left unfinished, left at a path other than the one the task names (including wrapped inside a zip or an output folder the engineer invented), or in the wrong format. Do not create or change any file in the workspace. """ + SCRIPT_CHECK + " " + IFC_CHECK + """ Any error is a FAIL; report the error count. If everything \
holds, reply with the single word PASS and nothing else. Otherwise reply with a numbered list of the gaps, each \
specific enough to fix: the file, the location, the wrong value, and the correct one."""


WORKER_LEDGER = WORKER + (" Before designing, create /tmp/ple/ledger.json: one"
    " row for every hard limit the task files impose (any shall, must not"
    " exceed, max, min, capacity, or code check), each row with id, source"
    " (file plus clause or page), kind (max|min|eq|check), limit, units, and"
    ' demand_source: "analysis" when the demand is a response computed by a'
    " structural, hydraulic, electrical or similar model that a reviewer"
    ' would re-run on other load cases, "given" when it is arithmetic on'
    " given data, a budget, a count or a code minimum. Then"
    " create /tmp/ple/check_ledger.py, which recomputes each row's demand from"
    " the deliverable files themselves - parse them, never hand-type a number -"
    " and prints a JSON array of rows {id, demand, limit, ratio, pass}, exiting"
    " 1 when any row fails or cannot be computed and 0 otherwise. Keep both"
    " files under /tmp/ple and never inside a deliverable path. Redesign until"
    " every ratio is <= 1; never relax a limit; cite the clause you satisfy."
    " If the task has no hard numeric limits, write an empty list and a check"
    " script that prints [] and exits 0. "
    + (SEARCH_WORKER if SEARCH else "")
    + (" If /tmp/ple/evaluate.py exists, the design-space evaluator, divide"
       " every \"analysis\" ratio in it by"
       f" {MARGIN:g}; the objective never gets a margin." if SEARCH else "")
    + (" If the ledger has \"analysis\" rows, also write"
       " /tmp/ple/anchors.json with 3 to 5 quantities that would expose a"
       " wrong model: [{\"id\", \"name\", \"units\", \"case\", \"value\","
       " \"basis\": [{\"factor\", \"clause\"}]}]. Give each a self-explanatory"
       " name: the element, its location, the load case and the direction."
       " Include the total applied"
       " load for a case and the largest element demand. The harness will"
       " re-derive these quantities independently." if ANCHORS else ""))

AUDIT_CONSISTENCY = (
    " Job 3 - consistency: the units and dimensions agree across every"
    " deliverable and source file; the schedule, the bill of materials and"
    " the drawings count the same items; the mass, energy and power"
    " balances close; every load stays within the derated rating of the"
    " component that carries it; the same quantity carries the same value"
    " everywhere. Spares, diversity factors and mating parts are legitimate"
    " exceptions - flag only unexplained differences."
)

VERIFIER_AUDIT = (
    "You audit whether an engineer's deliverables are complete and feasible."
    " You get the task, the engineer's hard-limit ledger"
    " (/tmp/ple/ledger.json), and the latest ledger-check output - never the"
    " engineer's summary. Do not trust the ledger's own pass column:"
    " recompute. With your tools (bash starts in {workdir}): Job 1 - read"
    " the task's source files and list every hard limit they impose (shall /"
    " must not exceed / max / min / capacity / code check); any limit"
    " MISSING from the ledger is a FAIL; name it with its file and clause."
    " Job 2 - packaging: list the contents of every delivered archive (e.g."
    " unzip -l) and delivery folder, and compare against every file, path,"
    " format and field name the task statement requires; any missing or"
    " misnamed file, or a wrong format, is a FAIL. Then open each"
    " deliverable and audit its key numbers: recompute them from the source"
    " files, do not estimate. Any error is a FAIL; report the error count."
    + " "
    + SCRIPT_CHECK
    + " "
    + IFC_CHECK
    + AUDIT_CONSISTENCY
    + " " + EVIDENCE_RULE + " " + REASONS_RULE
    + " If everything holds, reply with the single word PASS and nothing"
    " else. Otherwise reply with a numbered list of the gaps, each specific"
    " enough to fix: the file, the location, the wrong value, and the"
    " correct one."
)
if IMAGES:
  VERIFIER_AUDIT += IMAGE_PROMPT

GATE_FIX = """The hard-constraint gate FAILED: at least one ratio exceeds its limit, or a row could not be computed. Redesign the deliverables until every ratio is <= 1; do not relax a limit; cite the clause each redesign satisfies. Update /tmp/ple/ledger.json and /tmp/ple/check_ledger.py if the design changed, re-run the check script. Reply with the complete updated summary of all deliverables, in the same format as your previous summary."""

GATE_MISSING = """The hard-constraint gate could not run: /tmp/ple/check_ledger.py is missing or cannot execute. Create /tmp/ple/ledger.json (every hard limit in the task files - shall / must not exceed / max / min / capacity / code check - one row each with id, source clause, kind, limit, units) and /tmp/ple/check_ledger.py (recomputes each demand from the deliverable files, prints a JSON array of {id, demand, limit, ratio, pass}, exits 1 on any failure or uncomputable row, prints [] and exits 0 when the task has no hard numeric limits). Run it, make it pass. Reply with the complete updated summary of all deliverables, in the same format as your previous summary."""

REGISTER_WORKER = """This task requires a requirements register deliverable. Register-first rules:
1. Before designing, open every governing document listed below in full (long public standards: only the clauses the project documents point to).
2. Write the register deliverable first, in the columns the task names, one row per requirement: exact document, exact clause/table, value, what it binds. Register every requirement you find, including the ones that look trivially satisfied: a satisfied but unregistered requirement scores as failed.
3. Never cite a DO_NOT_CITE document as authority.
4. Design against the register; update it when you meet a new requirement.
5. Write one row per clause, not one row per document: one document per row, at most three clauses, the clause number exactly as printed."""

REGISTER_FIX = """The requirements register does not yet account for every governing document. For each uncited document listed below: open it, add its requirements to the register deliverable, or write the reason it binds nothing to /tmp/ple/no_requirements.json. Replace any citation of a DO_NOT_CITE document with the governing document that carries the requirement. Then reply with the complete updated summary of all deliverables, in the same format as your previous summary."""

# Clause decisions (D10-B): the register repair is a decision loop, not a
# free-form repair. READ_ONLY decider conversations classify every uncovered
# clause; harness code validates the verdicts; one TOOLS conversation merges
# the accepted rows and checks the rest.
DECIDER = """You decide which clauses a requirements register must cover. You get the task, the format example from the current register, and clauses listed as "n. document | clause | text" where n is an integer. For each listed clause decide whether the clause sets a requirement, a value, a method, an input to use, a tolerance, a reporting rule or a format that the register must cover; "none" is a normal answer for scope, background and descriptive clauses. Reply with ONLY a JSON list, one object per listed n, either {"n": <the integer n from the list>, "verdict": "row", "requirement": "<what it demands>", "value": "<the numbers printed in the clause>", "units": "<units, or empty>", "items": "<deliverables or parts it applies to>"} or {"n": <the integer n from the list>, "verdict": "none", "reason": "<why it binds nothing>"}. "value" may contain only numbers printed in the clause itself; never invent, convert or round a number. Do not create or change any file."""

CLAUSE_MERGE = """The requirements register must cover every requirement below. Keep every existing correct row; never invent a clause and never pad; one document per row, at most three clauses, the clause number exactly as the document prints it, and only numbers that the clause itself states. Do not cite as authority any document that the status statements call superseded, cancelled or reference only. If the deliverable is an archive, rebuild it and reopen it to check. Finally compare the deliverables with every row you added and end your reply with a line "DESIGN_GAPS:" followed by one line for each requirement the current design does not meet, or "DESIGN_GAPS: none"."""

ANCHOR_BLIND = """You cross-check an engineer's model by re-deriving analysis quantities independently. You get the task and a list of quantities (id, name, units, case) - never their values. For each id, derive the quantity by a SIMPLER independent method: global equilibrium, hand bounds, a direct sum of the applied loads from the source documents - not by re-running the engineer's model. An entry with a "design" (variable values) asks for the objective the task says to minimize or maximize, computed from the source data for exactly that design: reply its total as the entry's value, AND one extra entry per main component of it (each cost or demand term added into it), with id "<the entry's id> | <component name>" and its own number. Cite the document and clause for every factor and count you use. Compute with code, not by hand. Never read /tmp/ple or any output folder - those hold the engineer's files; use only the task's source documents. Do not create or change any file. Reply with ONLY a JSON list, one object per id: [{"id": <as given>, "value": <your derived number>, "units": "<units>", "method": "<the independent method, one line>", "basis": [{"factor": <number>, "clause": "<document plus clause>"}]}]."""

ANCHOR_ARBITER = """You arbitrate a disagreement about analysis quantities. You get the engineer's values with their basis, and an independent re-derivation of the same quantities. For each conflicting id, decide which side used a wrong assumption, load case, factor or unit, and name it with its document and clause; if you cannot decide, reply UNRESOLVED for that id. Compute with code where needed. Never read /tmp/ple or any output folder. Do not create or change any file. Reply with a numbered list, one line per conflicting id: either "the wrong assumption is ..., per <document and clause>" or "UNRESOLVED"."""

# Reviewer gate (D13-B): a blind reviewer lists checkable claims from the
# written deliverables, with exact quotes; harness code verifies each quote
# against the documents before the worker is asked to confirm the claims.
REVIEWER = """You prepare the marking sheet an expert reviewer would use for this task. You see the task and its
source files, never the engineer's work. With your tools (bash starts in {workdir}) read the source
files; never read /tmp/ple or any output folder. List at most 25 items, the most decisive first:
everything the task explicitly asks for; every contradiction, outdated value, missing input or
unsupported claim in the sources that a careful engineer must notice; every number a correct answer
must state, computed by you with code; every decision or recommendation it must take. Reply with
ONLY a JSON list, one object per item: {"n": <integer>, "item": "<what a correct answer states>",
"doc": "<path of the source document, or TASK>", "quote": "<verbatim text from that document, at
most 200 characters>", "numbers": [<values a correct answer states>]}. Do not invent evidence. Do
not create or change any file."""

REVIEW_ASK = """An independent reviewer who has not seen your work expects the points below. The reviewer can be
wrong: check each one against its source before you act. Correct or complete the deliverables where
a point is right and missing; do not pad, and keep the format the task asks for. For each n reply
with one line: "<n>: COVERED <file and location>", "<n>: FIXED <file and location>" or
"<n>: REJECTED <reason with its source>". After these lines, reply with the complete updated summary
of all deliverables, in the same format as your previous summary."""

REVIEW_REASK = """The reviewer gate is missing answers. Every numbered item below still needs a line "<n>: COVERED", "<n>: FIXED" or "<n>: REJECTED" with the reason; a COVERED or FIXED item whose numbers appear nowhere in the deliverables or the summary counts as unanswered too. Reply with the per-item lines and the complete updated summary of all deliverables, in the same format as your previous summary."""

# Document sweep (D8), lead-tested: extracts limit-language lines from every
# readable task document (text, PDF via pdftotext, docx, xlsx, dxf), ranks
# documents by hit count, and classifies superseded/cancelled/void/obsolete/
# archived documents as DO_NOT_CITE. Generic: no task ids, no grader access;
# it sees only what the agent sees.
DOC_SCAN = r"""
import html, os, re, subprocess, sys, zipfile

# Deterministic document sweep. Generic: no task ids, no grader access.
SKIP_DIRS = ("output", "templates")
DEAD = re.compile(r"supersed|cancel|void|obsolete|archive", re.I)
LIMIT = re.compile(r"\b(shall|must|maximum|minimum|exceed|at least|no more than|no less than|not less than|not more than|limit(?:ed|s)?|required?|allowable|cap|governs?)\b|<=|>=|≤|≥", re.I)
LONG, LONG_KEEP, SHORT_KEEP, CAP = 100, 4, 45, 220


def strip(x):
  return html.unescape(re.sub(r"<[^>]+>", " ", x))


def sheet_rows(z):
  # rows of every sheet as "a | b | c", shared and inline strings alike
  shared = []
  if "xl/sharedStrings.xml" in z.namelist():
    raw = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
    shared = [strip(a) for a in re.findall(r"<si\b.*?</si>|<si/>", raw, re.S)]
  out = []
  for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/[^/]+\.xml$", n)):
    raw = z.read(name).decode("utf-8", "replace")
    for row in re.findall(r"<row\b.*?</row>", raw, re.S):
      cells = []
      for attrs, body in re.findall(r"<c\b([^>]*[^/>])?>(.*?)</c>", row, re.S):
        v = " ".join(strip(body).split())
        if 't="s"' in attrs and v.isdigit() and int(v) < len(shared):
          v = " ".join(shared[int(v)].split())
        if v:
          cells.append(v)
      if cells:
        out.append(" | ".join(cells))
  return out


def text(p):
  low = p.lower()
  if low.endswith((".md", ".txt", ".yaml", ".yml", ".json")):
    return open(p, encoding="utf-8", errors="replace").read(400000)
  if low.endswith(".pdf"):
    try:
      r = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=90)
      if r.returncode == 0:
        return r.stdout.decode("utf-8", "replace")
    except OSError:
      pass
    try:
      import pypdfium2
      doc = pypdfium2.PdfDocument(open(p, "rb").read())
      return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    except ImportError:
      return ""
  if low.endswith(".docx"):
    x = zipfile.ZipFile(p).read("word/document.xml").decode("utf-8", "replace")
    x = re.sub(r"</w:tc>", " | ", x)
    return "\n".join(strip(a) for a in re.split(r"</w:p>|</w:tr>", x))
  if low.endswith(".xlsx"):
    return "\n".join(sheet_rows(zipfile.ZipFile(p)))
  if low.endswith(".dxf"):
    rows = open(p, encoding="utf-8", errors="replace").read(3000000).splitlines()
    return "\n".join(rows[i + 1] for i in range(len(rows) - 1) if rows[i].strip() in ("1", "3"))
  return None


def scan(root="."):
  live, dead, unread = {}, [], []
  for r, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS)
    for n in sorted(files):
      p = os.path.relpath(os.path.join(r, n), root)
      if n.startswith(".") or n.lower() in ("task.md", "readme.md", "readme.txt") or "license" in n.lower():
        continue
      try:
        body = text(os.path.join(root, p))
      except Exception:
        unread.append(p)
        continue
      if body is None:
        continue
      if DEAD.search(p):
        dead.append(p)
        continue
      seen, hits = set(), []
      for i, line in enumerate(body.splitlines(), 1):
        line = " ".join(line.split())
        if len(line) >= 12 and LIMIT.search(line) and line not in seen:
          seen.add(line)
          hits.append((i, line[:240]))
      live[p] = hits
  rows = []
  for p in sorted(live, key=lambda k: (len(live[k]) > LONG, len(live[k]))):
    keep = LONG_KEEP if len(live[p]) > LONG else SHORT_KEEP
    rows += [(p, i, s) for i, s in live[p][:keep]]
  return live, dead, unread, rows


if __name__ == "__main__":
  live, dead, unread, rows = scan(".")
  os.makedirs("/tmp/ple", exist_ok=True)
  with open("/tmp/ple/candidates.txt", "w", encoding="utf-8") as h:
    for n, (p, i, s) in enumerate(rows[:CAP], 1):
      h.write(f"{n}. {p}:{i}: {s}\n")
  print(f"DOCS={len(live)} DEAD={len(dead)} UNREAD={len(unread)} CANDIDATES_TOTAL={min(len(rows), CAP)} DROPPED={max(0, len(rows) - CAP)}")
  print("GOVERNING_DOCS")
  for p in sorted(live):
    print(f"  {p} ({len(live[p])} limit lines{', long: consult by clause' if len(live[p]) > LONG else ''})")
  print("DO_NOT_CITE")
  for p in dead:
    print("  " + p)
"""

# Register citation gate (D8): finds the newest register deliverable (csv/
# xlsx/json, workspace outside templates/ or inside a delivered zip) and
# checks every governing document with 1 to 100 limit lines is cited by
# document code or file stem, case- and separator-insensitive. The governing
# and DO_NOT_CITE document lists are embedded by the harness.
REGISTER_SCAN = r"""
import csv, html, io, json, os, re, zipfile

# Register citation check. The harness substitutes the two lists.
governing = __GOVERNING__
dead = __DEAD__


def strip(x):
  return html.unescape(re.sub(r"<[^>]+>", " ", x))


def sheet_rows(z, only=None):
  # rows of every sheet as "a | b | c", shared and inline strings alike;
  # `only` restricts reading to one worksheet path (the register sheet)
  shared = []
  if "xl/sharedStrings.xml" in z.namelist():
    raw = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
    shared = [strip(a) for a in re.findall(r"<si\b.*?</si>|<si/>", raw, re.S)]
  out = []
  for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/[^/]+\.xml$", n)):
    if only and name != only:
      continue
    raw = z.read(name).decode("utf-8", "replace")
    for row in re.findall(r"<row\b.*?</row>", raw, re.S):
      cells = []
      for attrs, body in re.findall(r"<c\b([^>]*[^/>])?>(.*?)</c>", row, re.S):
        v = " ".join(strip(body).split())
        if 't="s"' in attrs and v.isdigit() and int(v) < len(shared):
          v = " ".join(shared[int(v)].split())
        if v:
          cells.append(v)
      if cells:
        out.append(" | ".join(cells))
  return out


def register_sheet(z):
  # worksheet path of the sheet whose tab carries the register
  try:
    wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
    rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace")
  except (KeyError, zipfile.BadZipFile):
    return None
  rel = {}
  for tag in re.findall(r"<Relationship\b[^>]*/?>", rels):
    rid = re.search(r'Id="([^"]*)"', tag)
    target = re.search(r'Target="([^"]*)"', tag)
    if rid and target:
      rel[rid.group(1)] = target.group(1)
  for tag in re.findall(r"<sheet\b[^>]*/?>", wb):
    name = re.search(r'name="([^"]*)"', tag)
    rid = re.search(r'r:id="([^"]*)"', tag)
    if not name or not rid or not re.search(
        r"register|compliance matrix", name.group(1), re.I
    ):
      continue
    target = rel.get(rid.group(1), "").lstrip("/")
    if not target.startswith("xl/"):
      target = "xl/" + target
    return target
  return None


def code(p):
  # leading document code of a file name: "DC-02_Mechanical_..." -> [DC, 02]
  out = []
  for t in re.split(r"[^A-Za-z0-9]+", os.path.splitext(os.path.basename(p))[0]):
    digit = any(c.isdigit() for c in t)
    if not t or re.match(r"rev", t, re.I):
      break
    if not digit and (not t.isupper() or any(any(c.isdigit() for c in o) for o in out)):
      break
    out.append(t)
  return out if len("".join(out)) >= 4 else []


def finder(tokens):
  # tokens in order, any separators between them, not inside a longer code
  if not tokens:
    return None
  body = r"[^A-Za-z0-9]*".join(re.escape(t) for t in tokens)
  return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![0-9])", re.I)


def words(p):
  stem = os.path.splitext(os.path.basename(p))[0]
  return [t for t in re.split(r"[^A-Za-z0-9]+", stem) if t]


def cites(p, row):
  return any(f and f.search(row) for f in (finder(code(p)), finder(words(p))))


def parse(name, data, sheet=None):
  low = name.lower()
  if low.endswith(".xlsx"):
    return sheet_rows(zipfile.ZipFile(io.BytesIO(data)), only=sheet)
  body = data.decode("utf-8-sig", "replace")
  if low.endswith(".csv"):
    return [" | ".join(f for f in r if f) for r in csv.reader(io.StringIO(body))]

  def flat(x):
    if isinstance(x, dict):
      return " | ".join(flat(v) for v in x.values())
    if isinstance(x, list):
      return " | ".join(flat(v) for v in x)
    return str(x)

  x = json.loads(body)
  if isinstance(x, dict):
    lists = [v for v in x.values() if isinstance(v, list)]
    x = max(lists, key=len) if lists else [x]
  return [flat(v) for v in x]


def is_register(n):
  low = os.path.basename(n).lower()
  return "register" in low and low.endswith((".csv", ".xlsx", ".json"))


found = []  # (rank, mtime, label, name, bytes, sheet): a file named register wins
for root, dirs, files in os.walk("."):
  dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() != "templates")
  for n in sorted(files):
    p = os.path.join(root, n)
    try:
      if is_register(n):
        found.append((0, os.path.getmtime(p), p, n, open(p, "rb").read(), None))
      elif n.lower().endswith(".zip"):
        with zipfile.ZipFile(p) as z:
          for m in z.namelist():
            if is_register(m):
              found.append((1, os.path.getmtime(p), p + "!" + m, m, z.read(m), None))
            elif m.lower().endswith(".xlsx"):
              try:
                sheet = register_sheet(zipfile.ZipFile(io.BytesIO(z.read(m))))
              except Exception:
                continue
              if sheet:
                found.append((-1, os.path.getmtime(p), p + "!" + m, m, z.read(m), sheet))
      elif n.lower().endswith(".xlsx"):
        with zipfile.ZipFile(p) as z:
          sheet = register_sheet(z)
        if sheet:
          found.append((-2, os.path.getmtime(p), p, n, open(p, "rb").read(), sheet))
    except Exception:
      continue
rows, label = [], None
for _, _, label, name, data, sheet in sorted(found, key=lambda f: f[:3], reverse=True):
  try:
    rows = [r for r in parse(name, data, sheet) if r.strip()][1 if not name.lower().endswith(".json") else 0:]
    break
  except Exception:
    rows = []
uncited = [p for p in governing if not any(cites(p, r) for r in rows)]
live_codes = {tuple(t.lower() for t in code(p)) for p in __ALL_LIVE__}


def bad(p, row):
  if re.search(r"supersed|cancel", row, re.I) or not cites(p, row):
    return False
  if tuple(t.lower() for t in code(p)) not in live_codes:
    return True
  # a live revision shares this code: only the dead revision itself is wrong
  rev = re.search(r"rev[^A-Za-z0-9]*([A-Za-z0-9]+)", os.path.basename(p), re.I)
  return bool(rev and re.search(r"rev[^A-Za-z0-9]*" + re.escape(rev.group(1)) + r"(?![A-Za-z0-9])", row, re.I))


dead_rows = [r[:160] for r in rows if any(bad(p, r) for p in dead)]
print("REGISTER_ROWS=%d" % len(rows))
print("REGISTER_RESULT=" + json.dumps({"file": label, "rows": len(rows), "uncited": uncited, "dead_cited": len(dead_rows), "dead_rows": dead_rows[:10]}))
"""

# Reviewer gate (D13-B): verifies the blind reviewer's quotes against the
# documents. The harness substitutes the item list and the task text.
# A quote found in the document's extracted text or the task text is
# verified; an image or a scanned PDF (too little extractable text) keeps
# its item marked unverified; anything else is dropped as unverifiable.
REVIEW_SCAN = r"""
import html, json, os, re, subprocess, sys, zipfile

items = __ITEMS__
task = __TASK__


def strip(x):
  return html.unescape(re.sub(r"<[^>]+>", " ", x))


def sheet_rows(z):
  shared = []
  if "xl/sharedStrings.xml" in z.namelist():
    raw = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
    shared = [strip(a) for a in re.findall(r"<si\b.*?</si>|<si/>", raw, re.S)]
  out = []
  for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/[^/]+\.xml$", n)):
    raw = z.read(name).decode("utf-8", "replace")
    for row in re.findall(r"<row\b.*?</row>", raw, re.S):
      cells = []
      for attrs, body in re.findall(r"<c\b([^>]*[^/>])?>(.*?)</c>", row, re.S):
        v = " ".join(strip(body).split())
        if 't="s"' in attrs and v.isdigit() and int(v) < len(shared):
          v = " ".join(shared[int(v)].split())
        if v:
          cells.append(v)
      if cells:
        out.append(" | ".join(cells))
  return out


def text(p):
  low = p.lower()
  if low.endswith((".md", ".txt", ".yaml", ".yml", ".json", ".csv")):
    return open(p, encoding="utf-8", errors="replace").read(400000)
  if low.endswith(".pdf"):
    try:
      r = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=90)
      if r.returncode == 0:
        return r.stdout.decode("utf-8", "replace")
    except OSError:
      pass
    try:
      import pypdfium2
      doc = pypdfium2.PdfDocument(open(p, "rb").read())
      return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    except ImportError:
      return ""
  if low.endswith(".docx"):
    x = zipfile.ZipFile(p).read("word/document.xml").decode("utf-8", "replace")
    return "\n".join(strip(a) for a in re.split(r"</w:p>|</w:tr>", x))
  if low.endswith(".xlsx"):
    return "\n".join(sheet_rows(zipfile.ZipFile(p)))
  if low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")):
    return ""
  return None


def norm(s):
  return re.sub(r"\s+", " ", s).strip().lower()


SCANNED_CHARS = 200
out = []
for item in items:
  doc, quote = item.get("doc") or "", item.get("quote") or ""
  state, why = "dropped", ""
  body = None
  try:
    body = text(doc)
  except Exception as exc:
    body, why = None, type(exc).__name__
  if norm(quote) and norm(quote) in norm(task):
    state = "verified"
  elif body is None:
    state, why = "dropped", why or "unreadable or missing"
  elif not norm(body) and doc.lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")):
    state, why = "unverified", "image"
  elif len(norm(body)) < SCANNED_CHARS and doc.lower().endswith(".pdf"):
    state, why = "unverified", "scanned pdf"
  elif norm(quote) in norm(body):
    state = "verified"
  else:
    state, why = "dropped", "quote not found"
  out.append({"n": item.get("n"), "state": state, "why": why})
print("REVIEW_VERIFY=" + json.dumps({"items": out}))
"""

# Reviewer gate (D13-B): checks that the numbers behind COVERED/FIXED items
# occur in the deliverable files or the summary. Numbers compare within
# 0.5% after thousands separators are stripped.
REVIEW_NUMSCAN = r"""
import html, io, json, os, re, subprocess, sys, zipfile

required = __NUMBERS__
texts = [__TEXT__]
marker = __MARKER__
try:
  mark_time = os.path.getmtime(marker) if marker else None
except OSError:
  mark_time = None

SKIP_DIRS = ("templates",)
CAP_FILES, CAP_BYTES, CAP_TEXT = 300, 2000000, 200000


def strip(x):
  return html.unescape(re.sub(r"<[^>]+>", " ", x))


def sheet_rows(z):
  shared = []
  if "xl/sharedStrings.xml" in z.namelist():
    raw = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
    shared = [strip(a) for a in re.findall(r"<si\b.*?</si>|<si/>", raw, re.S)]
  out = []
  for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/[^/]+\.xml$", n)):
    raw = z.read(name).decode("utf-8", "replace")
    for row in re.findall(r"<row\b.*?</row>", raw, re.S):
      cells = []
      for attrs, body in re.findall(r"<c\b([^>]*[^/>])?>(.*?)</c>", row, re.S):
        v = " ".join(strip(body).split())
        if 't="s"' in attrs and v.isdigit() and int(v) < len(shared):
          v = " ".join(shared[int(v)].split())
        if v:
          cells.append(v)
      if cells:
        out.append(" | ".join(cells))
  return out


def member_text(z, name):
  low = name.lower()
  if low.endswith((".md", ".txt", ".yaml", ".yml", ".json", ".csv")):
    return z.read(name).decode("utf-8", "replace")
  if low.endswith(".pdf"):
    try:
      import pypdfium2
      doc = pypdfium2.PdfDocument(z.read(name))
      return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    except Exception:
      return None
  if low.endswith(".docx"):
    try:
      inner = zipfile.ZipFile(io.BytesIO(z.read(name)))
      x = inner.read("word/document.xml").decode("utf-8", "replace")
    except Exception:
      return None
    return "\n".join(strip(a) for a in re.split(r"</w:p>|</w:tr>", x))
  if low.endswith(".xlsx"):
    try:
      return "\n".join(sheet_rows(zipfile.ZipFile(io.BytesIO(z.read(name)))))
    except Exception:
      return None
  return None


def text(p):
  low = p.lower()
  if low.endswith((".md", ".txt", ".yaml", ".yml", ".json", ".csv")):
    return open(p, encoding="utf-8", errors="replace").read(400000)
  if low.endswith(".pdf"):
    try:
      r = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=90)
      if r.returncode == 0:
        return r.stdout.decode("utf-8", "replace")
    except OSError:
      pass
    try:
      import pypdfium2
      doc = pypdfium2.PdfDocument(open(p, "rb").read())
      return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    except ImportError:
      return ""
  if low.endswith(".docx"):
    x = zipfile.ZipFile(p).read("word/document.xml").decode("utf-8", "replace")
    return "\n".join(strip(a) for a in re.split(r"</w:p>|</w:tr>", x))
  if low.endswith(".xlsx"):
    return "\n".join(sheet_rows(zipfile.ZipFile(p)))
  return None


seen = 0
for root, dirs, files in os.walk("."):
  dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS)
  for n in sorted(files):
    if seen >= CAP_FILES:
      break
    p = os.path.join(root, n)
    try:
      if os.path.getsize(p) > CAP_BYTES:
        continue
      if mark_time is not None and os.path.getmtime(p) <= mark_time:
        continue
      if p.lower().endswith(".zip"):
        with zipfile.ZipFile(p) as z:
          for name in z.namelist():
            if seen >= CAP_FILES:
              break
            body = member_text(z, name)
            if body:
              seen += 1
              texts.append(body[:CAP_TEXT])
        continue
      body = text(p)
    except Exception:
      continue
    if body:
      seen += 1
      texts.append(body[:CAP_TEXT])

tokens = set()
for body in texts:
  for m in re.finditer(r"-?\d[\d,]*(?:\.\d+)?", body):
    try:
      tokens.add(float(m.group(0).replace(",", "")))
    except ValueError:
      pass
found = []
for n in required:
  if n == 0:
    if 0.0 in tokens:
      found.append(n)
  elif any(abs(t - n) <= 0.005 * abs(n) for t in tokens):
    found.append(n)
print("REVIEW_NUMBERS=" + json.dumps(
    {"found": found, "missing": [n for n in required if n not in found]}))
"""

REVIEW_VERDICT_LINE = re.compile(
    r"\s*\d+\s*[:.\-]\s*(COVERED|FIXED|REJECTED)\b", re.I)


def strip_review_verdicts(text):
  """Removes the per-item verdict lines from a reviewer-gate reply.

  The verdict lines are parsed separately; the remaining text is the
  worker's updated summary, or noise when nothing is left.

  Args:
    text: The raw reply carrying verdict lines and possibly a summary.

  Returns:
    The reply without verdict lines, stripped.
  """
  kept = [
      line for line in str(text or "").splitlines()
      if not REVIEW_VERDICT_LINE.match(line)
  ]
  return "\n".join(kept).strip()

# Package check (D8): log-only. Lists the workdir tree plus every zip's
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
DELIVERABLE_LINE = re.compile(r"\b(zip|submission|deliverable)s?\b", re.I)


def expected_deliverables(task):
  """Extracts deliverable filenames the task statement names.

  Deterministic and generic: backticked names carrying an extension, plus
  bare filenames on lines that mention zip, submission or deliverable.
  Filtered to shell-safe characters so the list can travel through the
  package-check command line. No placeholder handling: a parameterized
  placeholder name is logged as missing, never turned into a fix round.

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


def design_gap_lines(reply):
  """Extracts the requirement list after a reply's DESIGN_GAPS line.

  Args:
    reply: The clause-repair reply text (may be empty).

  Returns:
    The gap lines following "DESIGN_GAPS:", empty when the reply names none
    ("DESIGN_GAPS: none") or carries no such line.
  """
  lines, in_gaps = [], False
  for line in (reply or "").splitlines():
    text = line.strip().strip("*#`>_ ").strip()
    mark = re.match(r"DESIGN[_ ]GAPS\W*", text, re.I)
    if mark:
      lines, in_gaps = [], True
      text = text[mark.end():]
    if in_gaps and re.search(r"[A-Za-z0-9]", text):
      lines.append(text)
  first = lines[0].lstrip("-*0123456789.) ").lower() if lines else ""
  return [] if re.match(r"(none|no gaps|n/a)\b", first) else lines


def search_gap(result):
  """Computes the delivered design's gap to the search's best, in percent.

  Args:
    result: One SEARCH_RESULT JSON dict from search_runner.py.

  Returns:
    A float, positive when the best is better than the delivered design,
    or None when either objective is missing, non-numeric or zero.
  """
  best = result.get("objective")
  current = result.get("current_objective")
  if not isinstance(best, (int, float)) or not isinstance(
      current, (int, float)
  ):
    return None
  best, current = float(best), float(current)
  if abs(best) < 1e-12:
    return None
  if result.get("goal") == "min":
    return (current - best) / abs(best) * 100
  return (best - current) / abs(best) * 100


def printed_numbers(text):
  """Collects the float values printed in `text`.

  Thousands separators between digits are ignored, so "1,200" yields 1200;
  "0.5" inside "0.55" does not, because tokens are split, not substring
  matched.

  Args:
    text: Any text (may be empty or None).

  Returns:
    A set of floats.
  """
  clean = re.sub(r"(?<=\d),(?=\d)", "", str(text or ""))
  out = set()
  for token in re.findall(r"\d+(?:\.\d+)?", clean):
    try:
      out.add(float(token))
    except ValueError:
      pass
  return out


def anchor_key(value):
  """Normalizes an anchor id for matching across conversations.

  Args:
    value: An anchor id as written by either conversation.

  Returns:
    A lowercase key of the id's letters, digits and dots.
  """
  return re.sub(r"[^a-z0-9.]", "", str(value).lower())


# /tmp/ple holds the engineer's ledger and anchors; an output folder holds
# delivered files. The blind re-derivation must see neither: a command or
# path touches one when it names /tmp/ple, an output path segment, or the
# quoted name alone; words like check_output or capture_output stay allowed.
FORBIDDEN_PATH = re.compile(
    r"/tmp/ple|(?<![\w.-])output/|/output(?![\w.-])|['\"]output['\"]", re.I
)


class BlindSession:
  """Session wrapper that hides the engineer's files from the blind role.

  Delegates everything to the wrapped session - attribute writes included,
  so token accounting lands on the real session - except `exec` and
  `read_file`, which refuse any command or path touching /tmp/ple or an
  output folder by raising: `run_tool` turns the raise into an error string
  for the model. A refused call leaks nothing, so the reply still counts;
  the harness logs how many calls were refused.

  Args:
    session: Active `taskbridge.Session` for the task.
  """

  def __init__(self, session):
    self._session = session
    self.refused = 0

  def __getattr__(self, name):
    return getattr(self._session, name)

  def __setattr__(self, name, value):
    if name in ("_session", "refused"):
      super().__setattr__(name, value)
      return
    setattr(self._session, name, value)

  def _guard(self, arg):
    """Refuses a command or path that touches a forbidden location.

    Args:
      arg: The command string or file path about to be used.

    Raises:
      ValueError: The argument names /tmp/ple or an output folder.
    """
    if FORBIDDEN_PATH.search(str(arg)):
      self.refused += 1
      raise ValueError(f"forbidden path: {arg}")

  async def exec(self, command, timeout_sec=None):
    """Runs a command unless it touches a forbidden location.

    Args:
      command: The command to run in the task container.
      timeout_sec: Optional timeout in seconds, passed through.

    Returns:
      The wrapped session's command result dictionary.

    Raises:
      ValueError: The command names /tmp/ple or an output folder.
    """
    self._guard(command)
    return await self._session.exec(command, timeout_sec=timeout_sec)

  async def read_file(self, path):
    """Reads a file unless it lies in a forbidden location.

    Args:
      path: The file path to read.

    Returns:
      The wrapped session's file bytes.

    Raises:
      ValueError: The path is in /tmp/ple or an output folder.
    """
    self._guard(path)
    return await self._session.read_file(path)


def tool(name, description, optional=(), **params):
  """Builds an OpenAI function-tool definition dictionary.

  Args:
    name: Tool function name.
    description: Human-readable tool description.
    optional: Parameter names that the model may omit.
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
              "required": [k for k in params if k not in optional],
          },
      },
  }


# Images (D13-A): view_image renders drawings, scans and photos into the
# conversation, so the roles read dimensions and small text off the source
# documents instead of trusting text extraction. IMAGES=0 restores the
# text-only tool set.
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
VIEW_IMAGE = tool(
    "view_image",
    "View a drawing, scan or photo (PNG, JPEG, TIFF, BMP, GIF, WEBP or PDF)"
    " as an image in this conversation. View the whole sheet first, then"
    " zoom into regions; small text and dimensions are readable only when"
    " zoomed. `page` is the 1-based page number for a PDF. `region` crops to"
    " \"x0,y0,x1,y1\", fractions 0..1 of the sheet with y measured from the"
    " top.",
    optional=("page", "region"),
    path="string",
    page="integer",
    region="string",
)
TOOLS = TOOLS + ([VIEW_IMAGE] if IMAGES else [])
READ_ONLY = TOOLS[:2] + ([VIEW_IMAGE] if IMAGES else [])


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


def active_tools(tools, session):
  """Drops view_image when images are off or the API rejected them.

  Args:
    tools: List of OpenAI tool definitions for this role.
    session: Active `taskbridge.Session` for the task.

  Returns:
    `tools` unchanged, or a copy without view_image.
  """
  if IMAGES and not getattr(session, "images_disabled", False):
    return tools
  return [t for t in tools if t["function"]["name"] != "view_image"]


def region_px(region, width, height):
  """Converts a fraction region to pixels of the sheet.

  Args:
    region: Optional "x0,y0,x1,y1" string with fractions 0..1 of the sheet,
      y measured from the top; None or empty selects the whole sheet.
    width: Full sheet width in pixels.
    height: Full sheet height in pixels.

  Returns:
    Tuple (x0, y0, x1, y1) in pixels.

  Raises:
    ValueError: The region is not four fractions in increasing order.
  """
  if not region:
    return 0, 0, width, height
  try:
    parts = [float(v) for v in str(region).split(",")]
  except ValueError as exc:
    raise ValueError(
        "region must be x0,y0,x1,y1 fractions 0..1"
    ) from exc
  if (
      len(parts) != 4
      or not all(0 <= v <= 1 for v in parts)
      or parts[2] <= parts[0]
      or parts[3] <= parts[1]
  ):
    raise ValueError("region must be x0,y0,x1,y1 fractions 0..1 with x1>x0")
  return (
      round(parts[0] * width),
      round(parts[1] * height),
      round(parts[2] * width),
      round(parts[3] * height),
  )


def render_image(data, name, page=None, region=None):
  """Renders one view of an image file or a PDF page.

  Crops at full resolution first, then downscales to `IMAGE_SIDE` on the
  long side, so a zoomed region keeps the sheet's detail.

  Args:
    data: Raw bytes of the file.
    name: File name; its extension picks the decoder.
    page: 1-based page number, for PDFs and multi-page TIFFs.
    region: Optional fraction region as accepted by `region_px`.

  Returns:
    Tuple (mime, encoded, width, height, full_width, full_height) with the
    encoded PNG or JPEG view and its and the full sheet's pixel sizes.

  Raises:
    Exception: Any decode, page, or region error; the caller turns it into
      a tool error string.
  """
  from PIL import Image

  Image.MAX_IMAGE_PIXELS = 150_000_000
  low = name.lower()
  if low.endswith(".pdf"):
    import pypdfium2

    doc = pypdfium2.PdfDocument(data)
    count = len(doc)
    page_no = int(page) if page else 1
    if not 1 <= page_no <= count:
      raise ValueError(f"page {page_no} of {count}")
    doc_page = doc[page_no - 1]
    pw, ph = (float(v) for v in doc_page.get_size())
    full_w, full_h = round(pw), round(ph)
    x0, y0, x1, y1 = region_px(region, pw, ph)
    x0, y0 = min(max(x0, 0.0), pw), min(max(y0, 0.0), ph)
    x1, y1 = min(max(x1, x0 + 0.01), pw), min(max(y1, y0 + 0.01), ph)
    # pypdfium2 crops by margins (left, bottom, right, top) in points, with
    # the y origin at the bottom
    scale = IMAGE_SIDE / max(x1 - x0, y1 - y0, 1)
    pil = doc_page.render(
        scale=scale, crop=(x0, ph - y1, pw - x1, y0)
    ).to_pil()
  else:
    with Image.open(io.BytesIO(data)) as img:
      pages = getattr(img, "n_frames", 1)
      page_no = int(page) if page else 1
      if pages > 1:
        if not 1 <= page_no <= pages:
          raise ValueError(f"page {page_no} of {pages}")
        img.seek(page_no - 1)
        img.load()
      full_w, full_h = img.size
      box = region_px(region, full_w, full_h)
      pil = img.crop(box)
  if pil.mode in ("RGBA", "LA", "PA") or "transparency" in pil.info:
    pil = pil.convert("RGBA")
    white = Image.new("RGBA", pil.size, "white")
    pil = Image.alpha_composite(white, pil).convert("RGB")
  elif pil.mode == "1":
    pil = pil.convert("L")
  elif pil.mode not in ("RGB", "L"):
    pil = pil.convert("RGB")
  if max(pil.size) > IMAGE_SIDE:
    ratio = IMAGE_SIDE / max(pil.size)
    pil = pil.resize(
        (max(1, round(pil.width * ratio)), max(1, round(pil.height * ratio))),
        Image.LANCZOS,
    )
  buf = io.BytesIO()
  pil.save(buf, "PNG")
  encoded, mime = buf.getvalue(), "image/png"
  if len(encoded) > IMAGE_JPEG_BYTES:
    buf = io.BytesIO()
    pil.save(buf, "JPEG", quality=85)
    encoded, mime = buf.getvalue(), "image/jpeg"
  return mime, encoded, pil.width, pil.height, full_w, full_h


async def view_image(session, args, images):
  """Renders one image view and queues it for this turn's image message.

  Any failure returns an error string; the run never crashes on a bad
  file, and no image bytes reach the logs or the tool message.

  Args:
    session: Active `taskbridge.Session` connected to the task container.
    args: Parsed tool arguments (path, optional page and region).
    images: The turn's rendered images, appended to; None skips the
      transport.

  Returns:
    The tool message text.
  """
  if getattr(session, "images_disabled", False):
    return (
        "error: view_image is disabled for this session (the model API"
        " rejected images)"
    )
  path = str(args.get("path") or "")
  if not path:
    return "error: view_image needs a path"
  if not path.lower().endswith(IMAGE_TYPES):
    return f"error: view_image supports {', '.join(IMAGE_TYPES)}"
  try:
    data = await session.read_file(path)
  except Exception as exc:  # pylint: disable=broad-except
    return f"error: cannot read {path}: {type(exc).__name__}: {str(exc)[:120]}"
  try:
    mime, encoded, w, h, fw, fh = await asyncio.to_thread(
        render_image,
        data, path, args.get("page"), args.get("region")
    )
  except Exception as exc:  # pylint: disable=broad-except
    return f"error: cannot view {path}: {type(exc).__name__}: {str(exc)[:120]}"
  page, region = args.get("page"), args.get("region")
  label = (
      f"{path}"
      + (f", page {page}" if page else "")
      + (f", region {region}" if region else "")
  )
  if images is not None:
    images.append({
        "label": label,
        "mime": mime,
        "b64": base64.b64encode(encoded).decode("ascii"),
        "w": w,
        "h": h,
        "fw": fw,
        "fh": fh,
        "bytes": len(encoded),
    })
  return f"image attached below: {label}, full sheet {fw} x {fh} px"


def image_message(images):
  """Builds the one user message carrying this turn's rendered images.

  Single place for the transport format, so it can switch to tool-message
  content without touching the loop.

  Args:
    images: The rendered image dicts queued by `view_image`.

  Returns:
    An OpenAI user message whose content alternates a text part naming
    each image with the image_url part that holds it.
  """
  parts = []
  for image in images:
    parts.append({
        "type": "text",
        "text": (
            f"image: {image['label']} ({image['w']} x {image['h']} px of"
            f" {image['fw']} x {image['fh']} px sheet)"
        ),
    })
    parts.append({
        "type": "image_url",
        "image_url": {"url": f"data:{image['mime']};base64,{image['b64']}"},
    })
  return {"role": "user", "content": parts}


def image_parts(messages):
  """Lists the image_url parts of a conversation, oldest first.

  Args:
    messages: The conversation in OpenAI chat format.

  Returns:
    List of (message index, part index) pairs.
  """
  found = []
  for n, message in enumerate(messages):
    content = message.get("content")
    if not isinstance(content, list):
      continue
    for k, part in enumerate(content):
      if isinstance(part, dict) and part.get("type") == "image_url":
        found.append((n, k))
  return found


def trim_images(messages, budget=None):
  """Drops the oldest half of the conversation's images once over budget.

  Args:
    messages: The conversation, modified in place.
    budget: Maximum total image payload; defaults to `IMAGE_BUDGET`.

  Returns:
    The number of images dropped.
  """
  budget = IMAGE_BUDGET if budget is None else budget
  parts = image_parts(messages)
  total = sum(
      len(messages[n]["content"][k]["image_url"]["url"]) for n, k in parts
  )
  if total <= budget:
    return 0
  drop = parts[: max(1, len(parts) // 2)]
  for n, k in drop:
    messages[n]["content"][k] = {"type": "text", "text": IMAGE_DROP}
  return len(drop)


def strip_images(messages):
  """Replaces every image in the conversation by text.

  Args:
    messages: The conversation, modified in place.

  Returns:
    Whether any image existed.
  """
  parts = image_parts(messages)
  for n, k in parts:
    messages[n]["content"][k] = {"type": "text", "text": IMAGE_DROP}
  return bool(parts)


async def run_tool(session, fn, images=None):
  """Executes a single tool call in the task container and returns its output.

  Rewrites `fn["arguments"]` as canonical JSON (or `"{}"` if invalid) so the
  conversation history remains valid for strict endpoints. Any tool failure is
  returned as an error string for the model.

  Args:
    session: Active `taskbridge.Session` connected to the task container.
    fn: Function-call dictionary containing `name` and `arguments`.
    images: The turn's rendered images, appended to by view_image.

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
    if name == "view_image":
      return await view_image(session, args, images)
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


def prompt_estimate(messages):
  """Estimates a conversation's prompt size in tokens.

  One token per four characters of every message's text content and tool
  call arguments — the same rough ratio the stored runs show between
  characters and the gateway's token counts.

  Args:
    messages: The conversation, in OpenAI chat format.

  Returns:
    The estimated prompt size in tokens.
  """
  total = 0
  for m in messages:
    content = m.get("content")
    total += (
        len(content) if isinstance(content, str)
        else len(json.dumps(content or "", default=str))
    )
    calls = m.get("tool_calls")
    if calls:
      total += len(json.dumps(calls, default=str))
  return total // 4


# one compaction state per conversation (keyed by the list's identity;
# conversations live for the whole run)
_COMPACT_STATE = {}


def compact_prompt(messages):
  """Rewrites old tool results once when the prompt passes the threshold.

  One-shot: after a rewrite the conversation must dip below the threshold
  before it can compact again, so rewrites stay few and large (each one
  breaks the cache prefix). Tool results older than the last
  `COMPACT_ROUNDS` rounds are rewritten; system and user messages, the
  assistant's own text, tool call ids, the newest rounds, image contents
  and any result carrying a harness gate message are never touched. A
  marker in each rewrite tells the model how to get the text back.

  Args:
    messages: The conversation, modified in place.

  Returns:
    The index of the first rewritten message, or None when nothing was
    rewritten (below threshold, not armed, nothing compactable, or a
    rewrite that would save under 5% of the prompt).
  """
  state = _COMPACT_STATE.setdefault(id(messages), {"armed": True})
  total = prompt_estimate(messages)
  if total < COMPACT_THRESHOLD:
    state["armed"] = True
    return None
  if not state["armed"]:
    return None
  state["armed"] = False
  rounds = [
      i for i, m in enumerate(messages)
      if m.get("role") == "assistant" and m.get("tool_calls")
  ]
  if len(rounds) <= COMPACT_ROUNDS:
    return None
  cutoff = rounds[-COMPACT_ROUNDS]

  def touchable(m, i):
    content = m.get("content")
    return (
        m.get("role") == "tool" and i < cutoff
        and isinstance(content, str)
        and not any(mark in content for mark in COMPACT_GATE_MARKS)
    )

  # identical repeated results: keep the newest, point the older ones at it
  pointer = (
      "[... this tool result is identical to a later one; run the tool"
      " again to get the text back ...]"
  )
  seen = {}
  first = None
  for i, m in enumerate(messages):
    if not touchable(m, i) or len(m["content"]) <= len(pointer):
      continue
    digest = hash(m["content"])
    if digest in seen:
      messages[seen[digest]]["content"] = pointer
      first = min(first, seen[digest]) if first is not None else seen[digest]
    seen[digest] = i
  # head/tail truncation of long results
  for i, m in enumerate(messages):
    if not touchable(m, i) or len(m["content"]) <= 2 * COMPACT_KEEP:
      continue
    content = m["content"]
    lost = len(content) - 2 * COMPACT_KEEP
    messages[i]["content"] = (
        content[:COMPACT_KEEP]
        + f"\n[... {lost} characters cut; read the file again to get the"
        " full text ...]\n"
        + content[-COMPACT_KEEP:]
    )
    first = i if first is None else min(first, i)
  if first is None:
    return None
  if prompt_estimate(messages) > total - total // 20:
    return None  # rewrote under 5% of the prompt: not worth the cache break
  return first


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


async def agent(session, messages, tools, until, final=False, budget_share=0.7):
  """Runs the tool-calling loop on `messages` until the model answers.

  Prompts the model to wrap up immediately once fewer than `until` seconds
  remain on the task clock. When `final` is `True`, updates
  `session.final_message` with each non-empty response. The step also wraps
  up once `session.token_used` reaches `budget_share` of `TOKEN_BUDGET`,
  whether or not the step is final, so a runaway worker is stopped too.
  Consecutive 429s step the request down `EFFORT_LADDER` and hold the lower
  level for the following requests; the hold counts down inside the loop,
  so a long step recovers to the higher level instead of staying low. A
  step-down also restarts the retry waits, so reaching a lower level does
  not take the whole ladder of waits.

  Args:
    session: Active `taskbridge.Session` for the task.
    messages: Mutable conversation history list.
    tools: List of OpenAI tool definitions available to this role.
    until: Remaining task time threshold (in seconds) at which this step wraps
      up.
    final: Whether to record responses in `session.final_message`.
    budget_share: Fraction of `TOKEN_BUDGET` at which this step wraps up.

  Returns:
    The final text response produced by this agent step.
  """
  # head: the start of an answer cut off at the output limit
  nudges, head, waits = 0, "", iter(RETRY_WAITS)
  ladder = EFFORT_LADDER if EFFORT_FALLBACK else [EFFORT]
  idx = min(getattr(session, "effort_idx", 0), len(ladder) - 1)
  hold = getattr(session, "effort_hold", 0)
  # after the 10-request hold at a stepped-down level, try one level up
  if hold == 0 and idx > 0:
    idx -= 1
    hold = 10
  fours = 0  # consecutive 429s within this request
  while True:
    left = session.time_left()  # None when the task has no time limit
    used = getattr(session, "token_used", 0)
    over_budget = TOKEN_BUDGET > 0 and used >= budget_share * TOKEN_BUDGET
    if over_budget and not getattr(session, "budget_logged", False):
      session.budget_logged = True
      await session.log(
          f"budget: tokens={used} share={used / TOKEN_BUDGET:.2f}"
      )
    # a non-final step over the token budget wraps up like a step out of
    # time; FINALIZE still runs
    wrap_up = (left is not None and left < until) or over_budget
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
    if COMPACT and compact_prompt(messages) is not None:
      await session.log("compact: rewrote old tool results")
    if IMAGES:
      trim_images(messages)
    try:
      reply = await asyncio.wait_for(
          client.chat.completions.create(
              model=MODEL,
              messages=marked(messages),
              tools=active_tools(tools, session),
              tool_choice="none" if wrap_up else "auto",
              reasoning_effort=ladder[idx],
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
      status = getattr(exc, "status_code", None)
      if status == 400:
        # a context-full 400 cuts old tool results first; the images go
        # only when nothing is left to cut, and strip_images returning
        # False ends the loop once no image is left anywhere
        if CONTEXT_FULL.search(str(exc)) and await shorten(
            session, messages
        ):
          continue
        if strip_images(messages):
          session.images_disabled = True
          await session.log(
              "images: the model API rejected them; all images replaced"
              " by text and view_image disabled"
          )
          continue
      if status == 429:
        fours += 1
        if (
            EFFORT_FALLBACK
            and (fours == 4 or (fours > 4 and (fours - 4) % 2 == 0))
            and idx < len(ladder) - 1
        ):
          idx += 1
          hold = 10
          waits = iter(RETRY_WAITS)
          session.effort_idx = idx
          session.effort_hold = hold
          await session.log(f"effort: {ladder[idx]} after {fours} x 429")
      else:
        fours = 0
      if await recover(session, messages, exc, waits, until):
        continue
      raise
    waits = iter(RETRY_WAITS)
    fours = 0
    if hold > 0:
      hold -= 1
      if hold == 0 and idx > 0:
        # the hold ran out inside this step: one level back up, held again
        idx -= 1
        hold = 10
        await session.log(f"effort: {ladder[idx]} restored")
    session.effort_idx = idx
    session.effort_hold = hold
    if reply.usage:
      details = getattr(reply.usage, "prompt_tokens_details", None)
      await session.usage(
          MODEL,
          reply.usage.prompt_tokens,
          reply.usage.completion_tokens,
          getattr(details, "cached_tokens", 0) or 0,
      )
      # prompt + completion, counted per session for the token budget
      session.token_used = (
          getattr(session, "token_used", 0)
          + reply.usage.prompt_tokens
          + reply.usage.completion_tokens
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
    images = []
    for call in turn["tool_calls"]:
      await session.log(
          f"{call['function']['name']} {call['function']['arguments'][:200]}"
      )
      content = await run_tool(session, call["function"], images)
      messages.append(
          {"role": "tool", "tool_call_id": call["id"], "content": content}
      )
    if left is not None and messages[-1]["role"] == "tool":
      messages[-1]["content"] += (
          f"\n[{int((session.time_left() - until) // 60)} minutes left for this"
          " step]"
      )
    if images:
      messages.append(image_message(images))


async def _solve(session):
  """Executes the planner, worker, and verifier loop for `session`.

  Args:
    session: Active `taskbridge.Session` for the task.

  Returns:
    The final summary message from the worker.
  """
  total = session.time_left()

  # Reviewer number-scan marker: only deliverables written after this point
  # count as delivered
  marker_path = None
  try:
    await session.write_file("/tmp/ple/started", "")
    marker_path = "/tmp/ple/started"
  except Exception:  # pylint: disable=broad-except
    marker_path = None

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

  def budget_ok():
    """Whether optional steps may still start under the token budget."""
    return getattr(session, "token_used", 0) < 0.7 * TOKEN_BUDGET

  task = session.instruction
  expected = expected_deliverables(task) if REGISTER else []
  register_asked = REGISTER and bool(REGISTER_ASKED.search(task))
  plan = await agent(
      session,
      conversation(PLANNER, session, task),
      READ_ONLY,
      until(1 - PLAN_SHARE),
  )
  await session.log(f"plan: {plan[:1000]}")
  # Document sweep (D8, register-first): ranks the task's documents and
  # classifies dead ones before the worker designs. A failed sweep degrades
  # the register feature to inert, never crashes the run.
  governing = []
  dead_docs = []
  candidates_text = ""
  if register_asked:
    try:
      scan = await session.exec(
          f"timeout 300 python3 - <<'PLEDOCS'\n{DOC_SCAN}\nPLEDOCS",
          timeout_sec=300,
      )
      section = None
      for line in str(scan.get("output", "")).splitlines():
        stripped = line.strip()
        if stripped == "GOVERNING_DOCS":
          section = "governing"
          continue
        if stripped == "DO_NOT_CITE":
          section = "dead"
          continue
        if section == "governing" and stripped:
          hit = re.match(r"(.+?) \((\d+) limit lines", stripped)
          if hit:
            governing.append(
                {"path": hit.group(1), "hits": int(hit.group(2))}
            )
        elif section == "dead" and stripped:
          dead_docs.append(stripped)
      try:
        candidates_text = (
            await session.read_file(f"{LEDGER_DIR}/candidates.txt")
        ).decode("utf-8", "replace").strip("\n")
      except Exception:  # pylint: disable=broad-except
        candidates_text = ""
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"register: doc scan failed: {type(exc).__name__}")
      governing, dead_docs, candidates_text = [], [], []
  work = conversation(
      WORKER_LEDGER if LEDGER else WORKER, session, f"{task}\n\n## Plan\n{plan}"
  )
  if register_asked and (governing or dead_docs or candidates_text):
    work[-1]["content"] += "\n\n" + REGISTER_WORKER
    if governing:
      work[-1]["content"] += (
          "\n\n## Governing documents (open each in full before designing;"
          " long public standards: only the clauses the project documents"
          " point to)\n"
          + "\n".join(
              f"- {doc['path']} ({doc['hits']} limit lines)"
              for doc in governing
          )
      )
    if dead_docs:
      work[-1]["content"] += (
          "\n\n## DO_NOT_CITE - never cite these documents as authority\n"
          + "\n".join(f"- {path}" for path in dead_docs)
      )
    if candidates_text:
      work[-1]["content"] += (
          "\n\n## Candidate requirement lines from the task documents\n"
          + candidates_text
      )
  summary = await agent(session, work, TOOLS, until(CHECK_SHARE), final=True)
  gate_rounds = 0
  gate_detail = "(not run)"
  register_rounds = 0
  clause_rounds = 0
  # Register-overwrite protection (D11): the clause gate's fresh merge
  # conversations extend the register, but the worker conversation does not
  # know and rebuilds the package from its own old script. A pending note is
  # prefixed to the next message sent to `work`; the good register is saved
  # after the clause gate and restored when a later round shrinks it.
  register_note = ""
  register_good = None
  saved_rows = 0
  saved_missing = 0
  restores = 0

  def to_work(content):
    """Appends a user message to `work`, prefixing a pending register note.

    Args:
      content: The message text for the worker.

    Returns:
      None. Mutates `register_note` (nonlocal): the pending note prefixes
      the first message and is then cleared.
    """
    nonlocal register_note
    text = f"{register_note}\n\n{content}" if register_note else content
    register_note = ""
    work.append({"role": "user", "content": text})
  search_rounds = 0
  search_messages = 0
  search_requested = False
  objective_conflict = False

  async def extra_sweep() -> None:
    """Runs one search sweep outside the 3-sweep limit (D12).

    After an objective conflict was fixed: the sweep logs whether the
    corrected evaluator still shows a gap; no fix message is sent, the
    message limit stays as it is. Never raises.

    Args:
      None. Mutates `search_rounds` (nonlocal).
    """
    nonlocal search_rounds
    try:
      if not time_for(until(CHECK_SHARE / 2)):
        return
      search_rounds += 1
      for entry in await sweep_search():
        await log_search(entry)
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"search: extra sweep failed: {type(exc).__name__}")

  async def sweep_search():
    """Runs one search sweep: `list`, then every problem (max 6).

    Returns:
      A list of entries, one per problem: {"name", "result"} with the
      SEARCH_RESULT JSON dict, or {"name", "error"} when the runner listed
      nothing usable or the run failed.
    """
    names = []
    out = ""
    try:
      listing = await session.exec(
          f"timeout 295 python3 {LEDGER_DIR}/search_runner.py list",
          timeout_sec=300,
      )
      out = str(listing.get("output", ""))
      mark = out.rfind("SEARCH_PROBLEMS=")
      if mark != -1:
        parsed = json.loads(
            out[mark + len("SEARCH_PROBLEMS=") :].splitlines()[0]
        )
        if isinstance(parsed, list):
          names = [str(name) for name in parsed][:6]
    except Exception as exc:  # pylint: disable=broad-except
      return [{"name": "?", "error": f"{type(exc).__name__}: {exc}"[:200]}]
    if not names:
      mark = out.rfind("SEARCH_ERROR=")
      error = (
          out[mark:].splitlines()[0][:200]
          if mark != -1
          else "the runner listed no problems"
      )
      return [{"name": "?", "error": error}]
    entries = []
    for name in names:
      try:
        result = await session.exec(
            f"timeout 295 python3 {LEDGER_DIR}/search_runner.py run"
            f" {shlex.quote(name)} 260",
            timeout_sec=300,
        )
        out = str(result.get("output", ""))
        mark = out.rfind("SEARCH_RESULT=")
        if mark != -1:
          try:
            entries.append({
                "name": name,
                "result": json.loads(
                    out[mark + len("SEARCH_RESULT=") :].splitlines()[0]
                ),
            })
            continue
          except ValueError:
            pass
        mark = out.rfind("SEARCH_ERROR=")
        entries.append({
            "name": name,
            "error": (
                out[mark:].splitlines()[0][:200]
                if mark != -1
                else out[-200:]
            ),
        })
      except Exception as exc:  # pylint: disable=broad-except
        entries.append(
            {"name": name, "error": f"{type(exc).__name__}: {exc}"[:200]}
        )
    return entries

  async def log_search(entry):
    """Logs one problem's search outcome in the fixed format."""
    result = entry.get("result")

    def value(v):
      return f"{v:g}" if isinstance(v, (int, float)) else "-"

    if result is None:
      await session.log(
          f"search: round={search_rounds} problem={entry['name']} mode=-"
          f" evals=- feasible=- current=- best=- gap=- inert=-"
          f" ({str(entry.get('error', ''))[:120]})"
      )
      return
    gap = search_gap(result)
    await session.log(
        f"search: round={search_rounds} problem={entry['name']}"
        f" mode={result.get('mode', '-')}"
        f" evals={result.get('evaluations', '-')}"
        f" feasible={bool(result.get('feasible'))}"
        f" current={value(result.get('current_objective'))}"
        f" best={value(result.get('objective'))}"
        f" gap={'-' if gap is None else f'{gap:.1f}%'}"
        f" distinct={value(result.get('distinct_objectives'))}"
        f" inert={len(result.get('inert') or [])}"
    )

  def fake_evaluator(result):
    """Whether the objective is a constant over at least 10 evaluations."""
    try:
      evals = int(result.get("evaluations") or 0)
    except (TypeError, ValueError):
      return False
    return evals >= 10 and result.get("distinct_objectives") == 1

  def never_rejected(result):
    """Whether no point was rejected over at least 100 evaluations."""
    try:
      evals = int(result.get("evaluations") or 0)
    except (TypeError, ValueError):
      return False
    return evals >= 100 and not (result.get("rejected_by") or {})

  def search_message(entries):
    """Builds the ONE per-sweep fix message covering every problem.

    Args:
      entries: The list returned by `sweep_search`.

    Returns:
      The message text, or None when no problem needs a message.
    """
    parts = []
    for entry in entries:
      name = entry["name"]
      result = entry.get("result")
      if result is None:
        parts.append(
            f"## Problem {name}\nThe search failed: {entry['error']}\n"
            "Fix /tmp/ple/evaluate.py and /tmp/ple/space.json."
        )
        continue
      gap = search_gap(result)
      inert = [str(v) for v in (result.get("inert") or [])]
      errors = result.get("errors") or {}
      if errors:
        top = sorted(errors.items(), key=lambda kv: -kv[1])[:3]
        parts.append(
            f"## Problem {name}\nevaluate.py raised these errors; fix them"
            " first:\n"
            + "\n".join(f"- {message} x{count}" for message, count in top)
        )
      if fake_evaluator(result):
        parts.append(
            f"## Problem {name}\nThe objective is the same for every"
            " design, so evaluate.py does not compute it. Calculate the"
            " real objective from the source data; for the delivered"
            " design it must reproduce the value you reported."
        )
        continue
      if inert:
        parts.append(
            f"## Problem {name}\nThese variables have no effect in"
            f" evaluate.py: {', '.join(inert)}. In reality each one"
            " changes a cost, a capacity or a limit. Model them, or"
            " remove them and say why."
        )
      if not result.get("feasible"):
        rejected = result.get("rejected_by") or {}
        counts = (
            ", ".join(f"{k}: {v}" for k, v in rejected.items())
            or "none recorded"
        )
        parts.append(
            f"## Problem {name}\nNo feasible point found. Limits most often"
            f" rejected: {counts}. Check whether a limit, a unit or a range"
            " in /tmp/ple/space.json is wrong, or widen the space."
        )
      elif (
          result.get("current_feasible") is not True
          or not isinstance(result.get("current_objective"), (int, float))
      ):
        if result.get("feasible") and isinstance(
            result.get("objective"), (int, float)
        ):
          broken = ", ".join(
              str(limit) for limit in (result.get("current_failing") or [])
          )
          parts.append(
              f"## Problem {name}\nThe evaluator marks the delivered design"
              " infeasible"
              + (f": it breaks {broken}" if broken else "")
              + ", while a feasible better design exists: x ="
              f" {json.dumps(result.get('x'))} with objective"
              f" {result['objective']:g}. Either rebuild the deliverables on"
              " the best design, or fix the evaluator if it is wrong about"
              ' the delivered design, and update "current" in'
              " /tmp/ple/space.json."
          )
        else:
          parts.append(
              f"## Problem {name}\nThe evaluator and the deliverables"
              " disagree: for the delivered design the evaluator gives"
              f" {result.get('current_objective')!r}. Find which one is"
              " wrong and make them agree."
          )
      elif gap is not None and gap > 0.5:
        parts.append(
            f"## Problem {name}\nA better design exists: the delivered design"
            f" scores {result['current_objective']:g}, the search found"
            f" {result['objective']:g} (gap {gap:.1f}%). Best values:"
            f" {json.dumps(result.get('x'))}. Confirm it with the full"
            " calculation, rebuild ALL deliverables on it, and update"
            ' "current" in /tmp/ple/space.json.'
        )
    if not parts:
      return None
    if any(
        never_rejected(entry["result"])
        for entry in entries
        if entry.get("result") is not None
    ):
      parts.append(
          "No limit ever rejects a design: check that every hard limit is"
          " computed."
      )
    return (
        "The design-space search found gaps the deliverables must close:\n\n"
        + "\n\n".join(parts)
    )

  async def run_search() -> None:
    """Searches the worker's stated design space; routes gaps into fixes.

    The worker writes /tmp/ple/evaluate.py and /tmp/ple/space.json; harness
    code runs search_runner.py over them, so the objective is optimized by
    search, not by hand-picked values. At most 3 sweeps, one initial file
    request and 2 fix messages to `work`. Every sweep and message is
    time-guarded so finalising is never blocked; a remaining gap is visible
    in the last sweep's log lines. Any exception is logged, never raised,
    and a search reply never replaces `summary` under 200 characters.

    Args:
      None. Mutates `summary`, `search_rounds`, `search_messages`,
      `search_requested`.
    """
    nonlocal summary, search_rounds, search_messages, search_requested
    if not SEARCH or not SEARCH_RUNNER:
      return
    try:
      try:
        await session.read_file(f"{LEDGER_DIR}/space.json")
      except Exception:  # pylint: disable=broad-except
        if not SEARCH_KEYWORD.search(task):
          return
        if search_requested or not time_for(until(CHECK_SHARE / 2)):
          return
        search_requested = True
        to_work(SEARCH_REQUEST)
        reply = await agent(
            session, work, TOOLS, until(CHECK_SHARE / 2), final=True
        )
        if reply and len(reply) > 200:
          summary = reply
        if "NO_OBJECTIVE" in (reply or ""):
          return
        try:
          await session.read_file(f"{LEDGER_DIR}/space.json")
        except Exception:  # pylint: disable=broad-except
          return
      await session.write_file(
          f"{LEDGER_DIR}/search_runner.py", SEARCH_RUNNER
      )
      while search_rounds < 3:
        if not time_for(until(CHECK_SHARE / 2)):
          return
        search_rounds += 1
        entries = await sweep_search()
        for entry in entries:
          await log_search(entry)
        done = all(
            (result := entry.get("result")) is not None
            and result.get("feasible")
            and not fake_evaluator(result)
            and not result.get("inert")
            and (gap := search_gap(result)) is not None
            and gap <= 0.5
            for entry in entries
        )
        if done or search_messages >= 2:
          return
        message = search_message(entries)
        if message is None or not time_for(until(CHECK_SHARE / 2)):
          return
        search_messages += 1
        to_work(message)
        reply = await agent(
            session, work, TOOLS, until(CHECK_SHARE / 2), final=True
        )
        # Final-message protection: graders read final_message.md, so a
        # short or empty fix reply must never overwrite a real summary
        if reply and len(reply) > 200:
          summary = reply
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"search: failed: {type(exc).__name__}")
  margin_used = False
  current_register = ""

  async def run_gate() -> None:
    """Runs the ledger check; on a failure routes one gate redesign round.

    The gate is deterministic harness code, not a model verdict: it reads the
    check script's exit code, never trusts the model's account of it. A
    crashed check is a failure, never a crash of the run.

    Args:
      None. Mutates `summary`, `gate_rounds`, `gate_detail` (nonlocal).
    """
    nonlocal summary, gate_detail, gate_rounds
    if not LEDGER or gate_rounds >= GATE_ROUNDS:
      return
    gate_rounds += 1
    try:
      result = await session.exec(
          f"timeout 300 python3 {LEDGER_DIR}/check_ledger.py",
          timeout_sec=300,
      )
    except Exception as exc:  # pylint: disable=broad-except
      result = {"exit_code": 1, "output": f"the gate check crashed: {exc}"}
    code = result.get("exit_code")
    out = str(result.get("output", ""))
    if code == 124:
      out = f"check_ledger.py timed out\n{out}"
    gate_detail = out[-2000:]
    rows = fail = missing = "?"
    parsed_rows = []
    pos = out.rfind("[")
    while pos != -1:
      try:
        parsed = json.loads(out[pos : out.rfind("]", pos) + 1])
      except ValueError:
        parsed = None
      if isinstance(parsed, list) and parsed:
        parsed_rows = parsed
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
    await session.log(
        f"gate: round={gate_rounds} rows={rows} fail={fail} missing={missing}"
    )
    # Package check (D8): deterministic, log only - a missing expected
    # filename never triggers a fix round (placeholders would false-alarm).
    if expected:
      pkg_missing = []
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
        pkg_missing = []
      await session.log(
          f"package: expected={len(expected)} missing={len(pkg_missing)}"
      )
    if code == 0:
      await run_margin_round(parsed_rows)
      return
    if not time_for(until(CHECK_SHARE / 2)):
      return
    if code == 2 or "can't open file" in out or "No such file" in out:
      message = GATE_MISSING
    else:
      message = f"{GATE_FIX}\n\nCheck output:\n{gate_detail}"
    to_work(message)
    # Final-message protection: graders read final_message.md, so a short or
    # empty gate-round reply must never overwrite a real summary
    reply = (
        await agent(session, work, TOOLS, until(CHECK_SHARE / 2), final=True)
    )
    if reply and len(reply) > 200:
      summary = reply

  async def run_margin_round(parsed_rows):
    """After a passing gate, one redesign round for analysis rows over MARGIN.

    An "analysis" row whose ratio is in (MARGIN, 1] passed the hard gate but
    uses less margin than the re-analysis on unshown cases allows; the row
    is a response of the worker's own model, so the gate holds this check in
    harness code. The check script's output rows carry no demand_source, so
    the ledger is read and joined on id (string, stripped). Runs once per
    run, never for "given" rows, and the objective never gets a margin.

    Args:
      parsed_rows: The ledger check's JSON rows from this pass.

    Returns:
      None. Mutates `summary`, `margin_used` (nonlocal).
    """
    nonlocal summary, margin_used
    sources = {}
    try:
      ledger = json.loads(
          (await session.read_file(f"{LEDGER_DIR}/ledger.json")).decode(
              "utf-8", "replace"
          )
      )
      if isinstance(ledger, list):
        for row in ledger:
          if isinstance(row, dict) and row.get("id") is not None:
            sources[str(row["id"]).strip()] = row.get("demand_source")
    except Exception:  # pylint: disable=broad-except
      sources = {}
    over = [
        row for row in parsed_rows
        if isinstance(row, dict)
        and sources.get(str(row.get("id", "")).strip()) == "analysis"
        and isinstance(row.get("ratio"), (int, float))
        and MARGIN < row["ratio"] <= 1
    ]
    await session.log(f"gate: margin_rows={len(over)}")
    if (
        not over or margin_used or not time_for(until(CHECK_SHARE / 2))
        or not budget_ok()
    ):
      return
    margin_used = True
    named = "\n".join(
        f"- {row.get('id', '?')}: ratio {row['ratio']:g}" for row in over
    )
    to_work(
        "The hard-constraint gate PASSED, but these analysis rows use"
        " less than the required design margin (the design is"
        " re-analysed on cases you are not shown):\n" + named
        + f"\nRedesign so every listed demand/limit ratio is at most"
          f" {MARGIN:g}; do not relax a limit; cite the clause each"
          " redesign satisfies. Update /tmp/ple/ledger.json (keep the"
          " demand_source column) and /tmp/ple/check_ledger.py if the"
          " design changed, re-run the check script. The objective"
          " never gets a margin. Reply with the complete updated"
          " summary of all deliverables, in the same format as your"
          " previous summary."
    )
    reply = (
        await agent(session, work, TOOLS, until(CHECK_SHARE / 2), final=True)
    )
    if reply and len(reply) > 200:
      summary = reply

  async def scan_clauses():
    """Runs clause_gate.py in the workdir and parses its output.

    Returns:
      A dict with the CLAUSE_RESULT JSON under `result` plus the `uncovered`
      and `status` detail lines, or None when the scan printed nothing
      parsable.
    """
    check = await session.exec(
        "timeout 300 python3 - <<'PLECLAUSE'\n"
        + CLAUSE_SCAN.replace(
            '"__TASK_TEXT__"', json.dumps(str(task or "")[:20000]))
        + "\nPLECLAUSE",
        timeout_sec=300,
    )
    out = str(check.get("output", ""))
    mark = out.rfind("CLAUSE_RESULT=")
    if mark == -1:
      return None
    try:
      result = json.loads(out[mark + len("CLAUSE_RESULT=") :].splitlines()[0])
    except ValueError:
      return None
    if not isinstance(result, dict):
      return None
    uncovered, status, suspects, section = [], [], [], None
    for line in out.splitlines():
      stripped = line.strip()
      if stripped == "UNCOVERED":
        section = "uncovered"
      elif stripped == "STATUS_STATEMENTS":
        section = "status"
      elif stripped == "REGISTER_SUSPECTS":
        section = "suspects"
      elif stripped.startswith("- ") and section:
        (uncovered if section == "uncovered" else
         status if section == "status" else suspects).append(stripped[2:])
    return {
        "result": result, "uncovered": uncovered, "status": status,
        "suspects": suspects,
    }

  def note_scan(scan):
    """Remembers the register path from the latest clause scan (D12).

    The worker may repackage the register between scans, so every fresh
    scan updates the path; save_register_good and register_example then
    work on the deliverable as it is now, not as the first scan found it.

    Args:
      scan: The dict returned by `scan_clauses`, or None.

    Returns:
      None. Mutates `current_register` (nonlocal).
    """
    nonlocal current_register
    result = scan.get("result") if scan else None
    if isinstance(result, dict) and result.get("register"):
      current_register = str(result["register"])

  async def log_clauses(round_number, scan, decided=0, none_count=0,
                        needs_check=0):
    """Logs one clause scan in the fixed format.

    Args:
      round_number: 1-based scan number (1 = before the decision loop).
      scan: The dict returned by `scan_clauses`.
      decided: Clauses decided into accepted register rows.
      none_count: Clauses decided to bind nothing.
      needs_check: Clauses left for the merge conversation.
    """
    result = scan["result"]
    await session.log(
        f"clauses: round={round_number} rows={result.get('rows', '?')}"
        f" clauses={result.get('clauses', '?')}"
        f" missing={result.get('missing', '?')}"
        f" docs_uncited={len(result.get('uncited_docs') or [])}"
        f" decided={decided} none={none_count}"
        f" needs_check={needs_check}"
    )

  async def copy_register(src, base):
    """Copies a register deliverable to `base`.<ext>, byte for byte.

    The deliverable may live inside an archive, which scan_clauses reports
    as "path!member"; the copy runs inside the container so an xlsx
    survives verbatim.

    Args:
      src: The register path, optionally "path!member" inside an archive.
      base: The copy's path without extension; the script appends the
        extension of the member or file.

    Returns:
      The copy's path, from the script's REGISTER_COPY line.

    Raises:
      RuntimeError: The script printed no REGISTER_COPY line.
    """
    check = await session.exec(
        f"timeout 300 python3 - {shlex.quote(src)} {shlex.quote(base)}"
        f" <<'PLECOPY'\n{REGISTER_COPY}PLECOPY",
        timeout_sec=300,
    )
    out = str(check.get("output", ""))
    mark = out.rfind("REGISTER_COPY=")
    if mark == -1:
      detail = [line for line in out.splitlines() if line.strip()]
      raise RuntimeError(
          detail[-1][:120] if detail else "no REGISTER_COPY line"
      )
    return out[mark + len("REGISTER_COPY=") :].splitlines()[0].strip()

  async def register_example(path):
    """First rows of the current register, as the decider's format example.

    Reads from a byte-exact copy: a register inside an archive reaches the
    harness as "path!member", which read_file cannot open, so without the
    copy the decider would get no format example at all.

    Args:
      path: The register path, optionally "path!member" inside an archive.

    Returns:
      The register's first non-empty lines, or a fallback note when the
      copy or the text decode fails (an xlsx stays binary).
    """
    if not path:
      return "(no register deliverable found)"
    try:
      copied = await copy_register(path, f"{LEDGER_DIR}/register_example")
      data = (await session.read_file(copied)).decode("utf-8", "replace")
    except Exception:  # pylint: disable=broad-except
      return f"(open {path} with your tools to see the columns)"
    lines = [line for line in data.splitlines() if line.strip()][:5]
    if not lines or any("\x00" in line for line in lines):
      return f"(open {path} with your tools to see the columns)"
    return "\n".join(lines)

  def clause_batch_message(numbered, example):
    """Builds one decider message: task, format example, numbered clauses.

    Args:
      numbered: (number, row) pairs; the numbers are the clause's batch
        numbers, kept on the re-ask so an answer cannot land on the wrong
        document.
      example: The register's first rows, as the format example.

    Returns:
      The decider's user message text.
    """
    lines = "\n".join(
        f"- {number}. {row.get('document', '?')} |"
        f" {row.get('clause', '?')} | {row.get('text', '')}"
        for number, row in numbered
    )
    return (
        f"## Task\n{task}\n\n## Format example (first rows of the current"
        f" register)\n{example}\n\n## Clauses to decide\n{lines}"
    )

  def parse_decisions(reply):
    """Parses the decider's JSON list reply; unparseable means empty."""
    text = reply or ""
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
      return []
    try:
      parsed = json.loads(text[start : end + 1])
    except ValueError:
      return []
    return parsed if isinstance(parsed, list) else []

  async def decide_clauses(rows):
    """Runs the batched decision loop once over the uncovered clauses.

    Batches of 20 (max 8), each a fresh READ_ONLY conversation; a batch
    with unanswered clause numbers is asked once more for those only,
    keeping the original batch numbers, and only those numbers are
    accepted from the second reply.
    Verdicts are validated in harness code: a "row" whose value prints a
    number the clause does not print goes to needs_check, never to the
    register. Accepted rows land in /tmp/ple/register_rows.json and "none"
    verdicts merge into /tmp/ple/no_requirements.json (existing entries
    kept). Time and budget guard every conversation; a broken conversation
    leaves its clauses in needs_check.

    Args:
      rows: The uncovered.json rows [{"document", "clause", "text"}].

    Returns:
      (accepted, none_rows, needs_check) - lists of dicts.
    """
    accepted, none_rows, needs_check = [], [], []
    batches = [rows[i : i + 20] for i in range(0, len(rows), 20)][:8]
    example = await register_example(current_register)
    for batch in batches:
      if not time_for(until(CHECK_SHARE / 2)) or not budget_ok():
        break
      reply = await agent(
          session,
          conversation(
              DECIDER, session,
              clause_batch_message(list(enumerate(batch, 1)), example)
          ),
          READ_ONLY,
          until(CHECK_SHARE / 2),
      )
      numbered = list(enumerate(batch, 1))
      by_n = {}
      for decision in parse_decisions(reply):
        if isinstance(decision, dict) and "n" in decision:
          try:
            number = int(str(decision["n"]).strip())
          except ValueError:
            continue
          by_n.setdefault(number, decision)
      missing = [(n, row) for n, row in numbered if n not in by_n]
      if missing and time_for(until(CHECK_SHARE / 2)) and budget_ok():
        again = await agent(
            session,
            conversation(
                DECIDER, session, clause_batch_message(missing, example)
            ),
            READ_ONLY,
            until(CHECK_SHARE / 2),
        )
        allowed = {n for n, _ in missing}
        for decision in parse_decisions(again):
          if isinstance(decision, dict) and "n" in decision:
            try:
              number = int(str(decision["n"]).strip())
            except ValueError:
              continue
            if number in allowed:
              by_n.setdefault(number, decision)
      for number, row in numbered:
        decision = by_n.get(number)
        if decision is None:
          needs_check.append(row)
          continue
        if decision.get("verdict") != "row":
          none_rows.append({
              "document": row.get("document", ""),
              "clause": row.get("clause", ""),
              "reason": str(decision.get("reason", "")),
          })
          continue
        value = decision.get("value")
        if value and not (
            printed_numbers(value) <= printed_numbers(row.get("text"))
        ):
          needs_check.append(row)  # a number the clause does not print
          continue
        accepted.append({
            "document": row.get("document", ""),
            "clause": row.get("clause", ""),
            "requirement": str(decision.get("requirement", "")),
            "value": "" if value is None else str(value),
            "units": str(decision.get("units", "") or ""),
            "items": str(decision.get("items", "") or ""),
        })
    if accepted:
      await session.write_file(
          f"{LEDGER_DIR}/register_rows.json", json.dumps(accepted)
      )
    if none_rows:
      try:
        existing = json.loads(
            (
                await session.read_file(
                    f"{LEDGER_DIR}/no_requirements.json"
                )
            ).decode("utf-8", "replace")
        )
        if not isinstance(existing, list):
          existing = []
      except Exception:  # pylint: disable=broad-except
        existing = []
      known = {
          json.dumps(entry, sort_keys=True)
          for entry in existing
          if isinstance(entry, dict)
      }
      for entry in none_rows:
        marker = json.dumps(entry, sort_keys=True)
        if marker not in known:
          existing.append(entry)
          known.add(marker)
      await session.write_file(
          f"{LEDGER_DIR}/no_requirements.json", json.dumps(existing)
      )
    return accepted, none_rows, needs_check

  async def run_clause_gate() -> None:
    """Checks the register names every clause; runs ONE decision loop.

    Deterministic scan: the script lists the numbered clauses of every live
    task document, matches them against the register's rows, and writes
    /tmp/ple/uncovered.json. The decision loop classifies each uncovered
    clause in fresh READ_ONLY conversations (harness-validated), writes the
    accepted rows and the "none" verdicts, and then ONE fresh TOOLS
    conversation merges the rows into the register, opens the documents for
    needs_check clauses and uncited documents, and ends with the
    DESIGN_GAPS line; suspect register rows from the deterministic
    hygiene scan ride along in the same merge message, or get ONE
    merge of their own when the gate would otherwise stay silent
    (D13-A7); that list is sent ONCE to the worker conversation
    with the usual summary protection. The merge reply never replaces
    `summary`. No second decision round. Any exception is logged, never
    raised: the gate must not crash the run.

    Args:
      None. Mutates `summary`, `clause_rounds` (nonlocal).
    """
    nonlocal summary, clause_rounds, current_register, register_note
    if not register_asked or not CLAUSES or not CLAUSE_SCAN:
      return
    gaps_sent = False
    try:
      scan = await scan_clauses()
      if scan is None:
        return
      await log_clauses(1, scan)
      result = scan["result"]
      note_scan(scan)
      missing = int(result.get("missing") or 0)
      uncited = [str(doc) for doc in result.get("uncited_docs") or []]
      suspects = [str(s) for s in scan.get("suspects") or []]
      suspect_count = int(result.get("suspects") or len(suspects))
      row_limit = int(result.get("row_limit") or 0)
      hygiene_msg = ""
      if suspects or result.get("rows_over_limit"):
        lines = [f"- {s}" for s in suspects[:150]]
        if result.get("rows_over_limit"):
          lines.append(
              f"- the register has {int(result.get('rows') or 0)} rows")
        hygiene_msg = (
            "## Register hygiene\nThe scan flags these rows as"
            " suspect:\n" + "\n".join(lines)
            + "\nThe scan can be wrong. Check each row against its"
            " source. Correct the clause or the number, cite the"
            " document that really states the value, or split the row."
            " Delete a row only when no document supports it, and keep"
            " every row that is right. Put rows for hard requirements"
            " first."
            + (f" Keep at most {row_limit} rows." if row_limit else ""))
      if missing == 0 and not uncited:
        if not hygiene_msg:
          return
        if not time_for(until(CHECK_SHARE / 2)) or not budget_ok():
          return
        await agent(
            session,
            conversation(
                WORKER, session,
                f"{CLAUSE_MERGE}\n\n## Task\n{task}\n\n"
                + hygiene_msg,
            ),
            TOOLS,
            until(CHECK_SHARE / 2),
        )
        register_note = (
            "The register was extended by another engineer and is now"
            " the master copy. Never regenerate it from your script:"
            " read the current register, change only wrong rows, and"
            " repackage it."
        )
        scan = await scan_clauses()
        after, rows_after = 0, int(result.get("rows") or 0)
        if scan is not None:
          note_scan(scan)
          after = int(scan["result"].get("suspects") or 0)
          rows_after = int(scan["result"].get("rows") or 0)
          await log_clauses(2, scan, 0, 0, 0)
        await session.log(
            f"register_suspect before={suspect_count} after={after}"
            f" rows={rows_after}")
        await save_register_good(scan)
        return
      if not time_for(until(CHECK_SHARE / 2)) or not budget_ok():
        return
      try:
        uncovered = json.loads(
            (
                await session.read_file(f"{LEDGER_DIR}/uncovered.json")
            ).decode("utf-8", "replace")
        )
        if not isinstance(uncovered, list):
          uncovered = []
      except Exception:  # pylint: disable=broad-except
        uncovered = []
      if not uncovered:
        uncovered = []
        for line in scan["uncovered"][:150]:
          parts = line.split(" | ", 2)
          uncovered.append({
              "document": parts[0] if parts else "?",
              "clause": parts[1] if len(parts) > 1 else "",
              "text": parts[2] if len(parts) > 2 else line,
          })
      accepted, none_rows, needs_check = await decide_clauses(uncovered)
      clause_rounds = 1
      if accepted or needs_check or uncited:
        if time_for(until(CHECK_SHARE / 2)) and budget_ok():
          sections = []
          if accepted:
            sections.append(
                "## Accepted rows to merge\nMerge the rows from"
                f" {LEDGER_DIR}/register_rows.json into the register"
                " deliverable by script: map them to the register's columns,"
                " keep every existing correct row, add no duplicates, and"
                " write document and clause exactly as given."
            )
          if needs_check:
            sections.append(
                "## Clauses to open and decide in the documents\n"
                + "\n".join(
                    f"- {row.get('document', '?')} |"
                    f" {row.get('clause', '?')} | {row.get('text', '')[:300]}"
                    for row in needs_check
                )
            )
          if uncited:
            sections.append(
                "## Uncited documents\n"
                + "\n".join(f"- {doc}" for doc in uncited)
            )
          if scan["status"]:
            sections.append(
                "## Status statements\n"
                + "\n".join(f"- {line}" for line in scan["status"])
            )
          if hygiene_msg:
            sections.append(hygiene_msg)
          merge_reply = await agent(
              session,
              conversation(
                  WORKER, session, f"{CLAUSE_MERGE}\n\n## Task\n{task}\n\n"
                  + "\n\n".join(sections)
              ),
              TOOLS,
              until(CHECK_SHARE / 2),
          )
          register_note = (
              "The register was extended by another engineer and is now"
              " the master copy. Never regenerate it from your script:"
              " read the current register, change only wrong rows, and"
              " repackage it."
          )
          gaps = design_gap_lines(merge_reply)
          if gaps and not gaps_sent:
            gaps_sent = True
            await session.log(f"clauses: design_gaps={len(gaps)}")
            to_work(
                "A fresh review of the requirements register found"
                " requirements the current design does not meet:\n"
                + "\n".join(f"- {gap}" for gap in gaps)
                + "\n\nFix them, then reply with the complete updated"
                " summary of all deliverables, in the same format as"
                " your previous summary."
            )
            fix_reply = await agent(
                session, work, TOOLS, until(CHECK_SHARE / 2), final=True
            )
            # Final-message protection: graders read final_message.md, so a
            # short or empty fix reply must never overwrite a real summary
            if fix_reply and len(fix_reply) > 200:
              summary = fix_reply
      scan = await scan_clauses()
      after, rows_after = 0, int(result.get("rows") or 0)
      if scan is not None:
        note_scan(scan)
        after = int(scan["result"].get("suspects") or 0)
        rows_after = int(scan["result"].get("rows") or 0)
        await log_clauses(
            2, scan, len(accepted), len(none_rows), len(needs_check)
        )
      await session.log(
          f"register_suspect before={suspect_count} after={after}"
          f" rows={rows_after}")
      await save_register_good(scan)
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"clauses: gate failed: {type(exc).__name__}")

  async def save_register_good(scan):
    """Copies the register and remembers its row and missing counts.

    The copy is made inside the container as bytes, because the register
    usually arrives as "path!member" inside an archive and a text
    round-trip corrupts an xlsx; the saved file at
    /tmp/ple/register_good.<ext> is what a restore rebuilds from. A later
    scan that improves on the saved counts updates it (a legitimate
    improvement, not a loss).

    Args:
      scan: The dict returned by `scan_clauses`, or None.

    Returns:
      None. Mutates `register_good`, `saved_rows`, `saved_missing`
      (nonlocal); the counts are set only after the copy worked, and a
      failed copy is logged.
    """
    nonlocal register_good, saved_rows, saved_missing
    if not register_asked or not current_register:
      return
    result = scan.get("result") if scan else None
    if not isinstance(result, dict):
      return
    try:
      rows = int(result.get("rows") or 0)
      missing = int(result.get("missing") or 0)
    except (TypeError, ValueError):
      return
    try:
      target = await copy_register(
          current_register, f"{LEDGER_DIR}/register_good"
      )
    except Exception as exc:  # pylint: disable=broad-except
      detail = str(exc) or type(exc).__name__
      await session.log(f"clauses: save failed: {detail[:120]}")
      return
    register_good = target
    saved_rows, saved_missing = rows, missing
    await session.log(f"clauses: saved rows={rows} missing={missing}")

  async def run_register_watch() -> None:
    """Re-scans after later work rounds; restores a shrunken register.

    After every work round that follows the clause gate, and after
    FINALIZE, the clause scan runs again. Rows below 90% of the saved
    count or a missing count grown by more than 5 mean the worker rebuilt
    the package from its old script; ONE fresh CLAUSE_MERGE conversation
    then restores the lost rows from register_good and
    /tmp/ple/register_rows.json, keeping newer corrections. A scan that
    improves on the saved copy updates it. At most 2 restores per run,
    never raises.

    Args:
      None.
    """
    nonlocal restores
    if not register_good or restores >= 2:
      return
    if not time_for(until(CHECK_SHARE / 2)):
      return
    try:
      scan = await scan_clauses()
      if scan is None:
        return
      note_scan(scan)
      result = scan["result"]
      rows = int(result.get("rows") or 0)
      missing = int(result.get("missing") or 0)
      if rows >= saved_rows and missing <= saved_missing:
        if rows > saved_rows or missing < saved_missing:
          await save_register_good(scan)
        return
      if rows < 0.9 * saved_rows or missing > saved_missing + 5:
        if result.get("sheet"):
          # a sheet of a larger workbook is rebuilt from the worker's
          # script, and a byte restore would also undo later design
          # changes in the other sheets; surface the loss, never
          # restore. A pure register file, xlsx included, is restored.
          await session.log(
              f"clauses: watch: workbook sheet register shrank"
              f" rows={rows} missing={missing}; no restore (would undo"
              " design changes in other sheets)"
          )
          return
        if not budget_ok():
          return
        restores += 1
        message = (
            f"{CLAUSE_MERGE}\n\n## Task\n{task}\n\n"
            "The register lost rows in the last round. Restore it from"
            f" {register_good} (the saved good copy) and"
            f" {LEDGER_DIR}/register_rows.json: add back every lost row,"
            " keep any newer corrections, change nothing else, and"
            " repackage the register deliverable."
        )
        await agent(
            session,
            conversation(WORKER, session, message),
            TOOLS,
            until(CHECK_SHARE / 2),
        )
        after = await scan_clauses()
        note_scan(after)
        after_rows = int(after["result"].get("rows") or 0) if after else "?"
        after_missing = (
            int(after["result"].get("missing") or 0) if after else missing
        )
        await session.log(
            f"clauses: restored rows={rows}->{after_rows}"
            f" missing={after_missing}"
        )
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"clauses: watch failed: {type(exc).__name__}")

  async def run_register_gate() -> None:
    """Checks the register deliverable cites every governing document.

    Deterministic: a scan script matches each governing document with 1 to
    100 limit lines against the register's rows by document code or file
    stem, case- and separator-insensitive. Uncited documents and rows citing
    DO_NOT_CITE documents route into ONE fix round per run, so the gate
    cannot loop; a failed scan only costs the log line.

    Args:
      None. Mutates `summary`, `register_rounds` (nonlocal).
    """
    nonlocal summary, register_rounds
    if not register_asked:
      return
    forced = [doc["path"] for doc in governing if doc["hits"] >= 1]
    if not forced and not dead_docs:
      return
    rows = "?"
    uncited = []
    dead_cited = 0
    dead_rows = []
    try:
      script = (
          REGISTER_SCAN.replace("__GOVERNING__", json.dumps(forced))
          .replace("__DEAD__", json.dumps(dead_docs))
          .replace("__ALL_LIVE__", json.dumps([doc["path"] for doc in governing]))
      )
      check = await session.exec(
          f"timeout 300 python3 - <<'PLEREG'\n{script}\nPLEREG",
          timeout_sec=300,
      )
      out = str(check.get("output", ""))
      count = re.search(r"REGISTER_ROWS=(\d+)", out)
      if count:
        rows = int(count.group(1))
      mark = out.rfind("REGISTER_RESULT=")
      if mark != -1:
        parsed = json.loads(out[mark + len("REGISTER_RESULT=") :].strip())
        uncited = [str(path) for path in parsed.get("uncited", [])]
        dead_cited = int(parsed.get("dead_cited", 0))
        dead_rows = [str(row) for row in parsed.get("dead_rows", [])][:10]
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"register: check failed: {type(exc).__name__}")
      return
    await session.log(
        f"register: rows={rows} docs_cited={len(forced) - len(uncited)}"
        f" docs_uncited={len(uncited)} dead_cited={dead_cited}"
    )
    if not uncited and not dead_cited:
      return
    if register_rounds >= 1 or not time_for(
        until(CHECK_SHARE / 2)
    ) or not budget_ok():
      return
    register_rounds += 1
    hits_by_doc = {doc["path"]: doc["hits"] for doc in governing}
    detail = []
    # the documents with the most limit lines first: the biggest recall loss
    for path in sorted(uncited, key=lambda p: -hits_by_doc.get(p, 0)):
      doc_lines = [
          line for line in candidates_text.splitlines() if path in line
      ]
      detail.append(
          f"- {path}"
          + ("\n  " + "\n  ".join(doc_lines) if doc_lines else "")
      )
    message = (
        f"{REGISTER_FIX}\n\nUncited governing documents:\n" + "\n".join(detail)
    )
    if dead_rows:
      message += (
          "\n\nThese register rows cite DO_NOT_CITE documents; replace each"
          " citation with the governing document that carries the"
          " requirement:\n" + "\n".join(f"- {row}" for row in dead_rows)
      )
    to_work(message)
    # Final-message protection: graders read final_message.md, so a short or
    # empty register-round reply must never overwrite a real summary
    reply = (
        await agent(session, work, TOOLS, until(CHECK_SHARE / 2), final=True)
    )
    if reply and len(reply) > 200:
      summary = reply

  await run_search()

  async def run_anchors() -> bool:
    """Cross-checks the worker's analysis quantities and objective blind.

    Reads /tmp/ple/anchors.json (the worker writes it when the ledger has
    "analysis" rows) and adds one objective anchor per problem in
    /tmp/ple/space.json (at most 3): "objective of design {current}",
    with the units and goal from the problem and the evaluator's
    current_objective as the engineer's value. A fresh READ_ONLY
    conversation re-derives each quantity from the task's source
    documents without ever seeing the value or basis, through a
    `BlindSession` that refuses /tmp/ple and any output folder; a refused
    call leaks nothing, so the reply still counts and the number of
    refusals is logged. The objective anchors run even when anchors.json
    is missing, and the blind agent is asked for the objective's main
    components too, each with its own number, so the arbiter can see
    which component differs. A relative difference above
    ANCHOR_TOLERANCE percent (of the larger magnitude) is a conflict. All
    conflicts go to ONE arbiter conversation, whose verdict is sent ONCE to
    the worker: fix per the named wrong assumption, and design for the
    higher demand where the arbiter leaves the conflict UNRESOLVED. One
    round, never raises: a failure costs the log line only.

    Args:
      None. Mutates `summary`, `objective_conflict` (nonlocal).

    Returns:
      Whether a finding was sent to the worker conversation (the caller
      re-runs the gate after it, and re-runs the search once more when
      the objective was among the conflicts).
    """
    nonlocal summary, objective_conflict
    objective_conflict = False
    if not ANCHORS or not LEDGER:
      return False
    try:
      try:
        raw = (await session.read_file("/tmp/ple/anchors.json")).decode(
            "utf-8", "replace"
        )
        parsed = json.loads(raw)
      except Exception:  # pylint: disable=broad-except
        parsed = None
      anchors = parsed if isinstance(parsed, list) else []
      checks = [
          anchor for anchor in anchors
          if isinstance(anchor, dict) and anchor.get("id") is not None
      ]
      objective_anchors = []

      async def fresh_objective(problem):
        """The evaluator's objective for the problem's current design.

        Runs `search_runner.py value` instead of reusing the last sweep's
        number: run_gate and its margin round can change the design and
        space.json after the sweep, and a new design must never be
        compared with a stale value.

        Args:
          problem: One problem dict from /tmp/ple/space.json.

        Returns:
          The current objective as a float, or None (logged) when the
          runner fails.
        """
        name = str(problem.get("name"))
        try:
          out = await session.exec(
              f"timeout 60 python3 {LEDGER_DIR}/search_runner.py value"
              f" {shlex.quote(name)}",
              timeout_sec=60,
          )
          text = str(out.get("output", ""))
          mark = text.rfind("SEARCH_VALUE=")
          if mark == -1:
            raise RuntimeError("no SEARCH_VALUE line")
          parsed = json.loads(
              text[mark + len("SEARCH_VALUE=") :].splitlines()[0]
          )
          value = (
              parsed.get("objective") if isinstance(parsed, dict) else None
          )
          if not isinstance(value, (int, float)):
            raise RuntimeError("no numeric objective")
          return float(value)
        except Exception as exc:  # pylint: disable=broad-except
          await session.log(
              f"anchors: value failed: {name}: {str(exc)[:80]}"
          )
          return None

      try:
        space = json.loads(
            (await session.read_file(f"{LEDGER_DIR}/space.json")).decode(
                "utf-8", "replace"
            )
        )
        problems = (
            space.get("problems")
            if isinstance(space, dict) else None
        )
        for problem in (problems or [])[:3]:
          if not isinstance(problem, dict):
            continue
          current = problem.get("current")
          if not isinstance(current, dict) or not current:
            continue
          value = await fresh_objective(problem)
          if value is None:
            continue
          objective_anchors.append({
              "id": f"OBJ{len(objective_anchors) + 1}",
              "name": (
                  "objective of the delivered design:"
                  f" {problem.get('name')}"
              ),
              "units": problem.get("units", ""),
              "goal": problem.get("goal", ""),
              "design": current,
              "value": value,
          })
      except Exception:  # pylint: disable=broad-except
        objective_anchors = []
      checks.extend(objective_anchors)
      ask = [
          {
              "id": anchor.get("id"),
              "name": anchor.get("name"),
              "units": anchor.get("units"),
              "case": anchor.get("case"),
          }
          for anchor in checks
          if not isinstance(anchor.get("design"), dict)
      ] + [
          {
              "id": anchor["id"],
              "name": anchor["name"],
              "units": anchor["units"],
              "goal": anchor["goal"],
              "design": anchor["design"],
          }
          for anchor in objective_anchors
      ]
      if not ask or not time_for(until(CHECK_SHARE / 2)):
        return False
      wrapper = BlindSession(session)
      reply = await agent(
          wrapper,
          conversation(
              ANCHOR_BLIND,
              wrapper,
              "## Task\n"
              f"{task}\n\n## Quantities to derive\n{json.dumps(ask)}",
          ),
          READ_ONLY,
          until(CHECK_SHARE / 2),
      )
      if wrapper.refused:
        await session.log(f"anchors: refused={wrapper.refused}")
      pos = reply.find("[")
      derived = None
      if pos != -1:
        try:
          derived = json.loads(reply[pos : reply.rfind("]", pos) + 1])
        except ValueError:
          derived = None
      if not isinstance(derived, list):
        await session.log("anchors: derivations unparsable")
        return False
      by_id = {}
      for item in derived:
        if isinstance(item, dict) and item.get("id") is not None:
          by_id[anchor_key(item["id"])] = item
      conflicts = []
      for anchor in checks:
        if not isinstance(anchor, dict) or anchor.get("id") is None:
          continue
        item = by_id.get(anchor_key(anchor["id"]))
        if not item:
          continue
        try:
          anchor_value = float(anchor["value"])
          blind_value = float(item["value"])
        except (KeyError, TypeError, ValueError):
          continue
        diff = abs(anchor_value - blind_value) / max(
            abs(anchor_value), abs(blind_value), 1e-12
        ) * 100
        if diff > ANCHOR_TOLERANCE:
          conflicts.append(anchor)
      objective_conflict = bool(objective_anchors) and any(
          anchor in objective_anchors for anchor in conflicts
      )
      unanswered = len({
          anchor_key(entry["id"]) for entry in ask if entry.get("id") is not None
      } - set(by_id))
      await session.log(
          f"anchors: n={len(checks)} conflicts={len(conflicts)}"
          f" obj={len(objective_anchors)} unanswered={unanswered}"
      )
      if not conflicts or not time_for(until(CHECK_SHARE / 2)):
        return False
      verdict = await agent(
          session,
          conversation(
              ANCHOR_ARBITER,
              session,
              "## Engineer's values\n"
              f"{json.dumps(conflicts)}\n\n## Independent derivations\n"
              # for a conflicting objective anchor, its component entries
              # go along, so the arbiter sees which component differs
              + json.dumps(
                  [
                      item
                      for item in derived
                      if isinstance(item, dict)
                      and item.get("id") is not None
                      and (
                          any(
                              anchor_key(item.get("id"))
                              == anchor_key(anchor.get("id"))
                              for anchor in conflicts
                          )
                          or any(
                              isinstance(anchor.get("design"), dict)
                              and str(item["id"]).startswith(
                                  str(anchor.get("id"))
                              )
                              for anchor in conflicts
                          )
                      )
                  ]
              ),
          ),
          READ_ONLY,
          until(CHECK_SHARE / 2),
      )
      verdict = (verdict or "").strip()
      if not verdict:
        return False
      await session.log(f"anchors: arbiter: {verdict[:300]}")
      to_work(
          "A blind re-derivation of your analysis quantities disagreed"
          " with /tmp/ple/anchors.json; an arbiter compared both"
          " derivations:\n"
          + verdict[:2000]
          + "\n\nFix the wrong assumption it names, with its citation;"
          " for every conflict left UNRESOLVED, redesign the affected"
          " checks for the higher of the two demands. Update"
          " /tmp/ple/ledger.json and /tmp/ple/anchors.json if the design"
          " changed, re-run the check script, then reply with the"
          " complete updated summary of all deliverables, in the same"
          " format as your previous summary."
      )
      fix_reply = (
          await agent(session, work, TOOLS, until(CHECK_SHARE / 2), final=True)
      )
      # Final-message protection: graders read final_message.md, so a short
      # or empty anchor-round reply must never overwrite a real summary
      if fix_reply and len(fix_reply) > 200:
        summary = fix_reply
      return True
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"anchors: failed: {type(exc).__name__}")
      return False

  review_done = False

  async def run_reviewer() -> None:
    """Runs the blind reviewer gate over the written deliverables (D13-B).

    Skipped when REVIEW is off, when it already ran, when
    /tmp/ple/space.json exists (a searched design space has its own
    gates), or when time or budget run short. A blind READ_ONLY
    conversation through a `BlindSession` lists up to 25 checkable claims
    with exact quotes; harness code verifies each quote against the
    documents (image files and scanned PDFs keep their item marked
    unverified, everything unverifiable is dropped), the worker answers
    COVERED/FIXED/REJECTED per kept item, and COVERED/FIXED numbers must
    occur in the deliverables or the summary; failing items are re-asked
    once. The verdict list never becomes the final message, and a failure
    at any step never blocks delivery.

    Args:
      None. Mutates `summary`, `review_done` (nonlocal).
    """
    nonlocal summary, review_done
    if not REVIEW or review_done:
      return
    try:
      await session.read_file(f"{LEDGER_DIR}/space.json")
      return
    except Exception:
      pass
    if not time_for(until(CHECK_SHARE / 2)) or not budget_ok():
      return
    review_done = True
    try:
      reply = await agent(
          session,
          conversation(REVIEWER, BlindSession(session), task),
          READ_ONLY,
          until(CHECK_SHARE / 2),
      )
      start, end = (reply or "").find("["), (reply or "").rfind("]")
      parsed = []
      if start != -1 and end > start:
        try:
          parsed = json.loads(reply[start : end + 1])
        except ValueError:
          parsed = []
      items = []
      for entry in parsed if isinstance(parsed, list) else []:
        if not isinstance(entry, dict):
          continue
        try:
          n = int(entry.get("n"))
        except (TypeError, ValueError):
          continue
        item, doc = str(entry.get("item") or ""), str(entry.get("doc") or "")
        quote = str(entry.get("quote") or "")
        raw = entry.get("numbers")
        numbers = []
        if isinstance(raw, list):
          for v in raw:
            if isinstance(v, bool):
              continue
            if isinstance(v, (int, float)):
              f = float(v)
              if math.isfinite(f):
                numbers.append(v if isinstance(v, int) else f)
            elif isinstance(v, str):
              m = re.search(r"-?\d[\d,]*(?:\.\d+)?", v)
              if not m:
                continue
              body = m.group(0).replace(",", "")
              try:
                numbers.append(
                    int(body) if re.fullmatch(r"-?\d+", body) else float(body))
              except ValueError:
                continue
        if item and doc and quote:
          items.append({
              "n": n, "item": item, "doc": doc, "quote": quote,
              "numbers": numbers,
          })
      items = items[:25]
      if not items:
        await session.log("review: no items")
        return
      check = await session.exec(
          "timeout 300 python3 - <<'PLEREVQ'\n"
          + REVIEW_SCAN.replace("__ITEMS__", json.dumps(items)).replace(
              "__TASK__", json.dumps(task))
          + "\nPLEREVQ",
          timeout_sec=300,
      )
      out = str(check.get("output", ""))
      mark = out.rfind("REVIEW_VERIFY=")
      if mark == -1:
        await session.log("review: verify failed")
        return
      states = {
          entry["n"]: entry
          for entry in json.loads(
              out[mark + len("REVIEW_VERIFY="):].strip()
          ).get("items", [])
          if isinstance(entry, dict) and "n" in entry
      }
      kept = [
          item for item in items
          if states.get(item["n"], {}).get("state")
          in ("verified", "unverified")
      ]
      dropped = len(items) - len(kept)
      unverified = sum(
          1 for item in kept
          if states[item["n"]]["state"] == "unverified"
      )
      await session.log(
          f"review: items={len(items)} kept={len(kept)}"
          f" dropped={dropped} unverified={unverified}"
      )
      if not kept:
        return
      listing = []
      for item in kept:
        scanned = states[item["n"]]["state"] == "unverified"
        listing.append(
            f'{item["n"]}. {item["item"]} (quote from {item["doc"]}:'
            f' "{item["quote"][:160]}"; numbers:'
            f' {json.dumps(item["numbers"])})'
            + (" [unverified quote: the document is a scan or image]"
               if scanned else "")
        )
      to_work(f"{REVIEW_ASK}\n\n" + "\n".join(listing))
      verdict = await agent(
          session, work, TOOLS, until(CHECK_SHARE / 2)
      )
      verdicts = {}
      for line in str(verdict or "").splitlines():
        m = re.match(
            r"\s*(\d+)\s*[:.\-]\s*(COVERED|FIXED|REJECTED)\b", line, re.I
        )
        if m:
          verdicts[int(m.group(1))] = m.group(2).upper()
      residue = strip_review_verdicts(verdict)
      if len(residue) > 200:
        summary = residue
      required = []
      for item in kept:
        if (
            verdicts.get(item["n"]) in ("COVERED", "FIXED")
            and item["numbers"]
        ):
          required.extend(item["numbers"])
      found = set()
      if required:
        check2 = await session.exec(
            "timeout 300 python3 - <<'PLEREVN'\n"
            + REVIEW_NUMSCAN.replace(
                "__NUMBERS__", json.dumps(required)
            ).replace("__TEXT__", json.dumps((summary or "")[-20000:]))
            .replace("__MARKER__", json.dumps(marker_path))
            + "\nPLEREVN",
            timeout_sec=300,
        )
        out2 = str(check2.get("output", ""))
        mark2 = out2.rfind("REVIEW_NUMBERS=")
        if mark2 != -1:
          found = set(
              json.loads(
                  out2[mark2 + len("REVIEW_NUMBERS="):].strip()
              ).get("found", [])
          )
      failing = []
      for item in kept:
        state = verdicts.get(item["n"])
        if state is None:
          failing.append(item)
        elif state in ("COVERED", "FIXED") and item["numbers"]:
          if not all(num in found for num in item["numbers"]):
            failing.append(item)
      await session.log(
          f"review: verdicts={len(verdicts)} failing={len(failing)}"
      )
      if not failing:
        return
      detail = "\n".join(f'{item["n"]}. {item["item"]}' for item in failing)
      to_work(f"{REVIEW_REASK}\n\n{detail}")
      prev_final = session.final_message
      fix_reply = await agent(
          session, work, TOOLS, until(CHECK_SHARE / 2), final=True
      )
      # Final-message protection: the verdict list and a short re-ask reply
      # must never overwrite a real summary
      residue = strip_review_verdicts(fix_reply)
      if len(residue) > 200:
        summary = residue
        session.final_message = residue
      elif residue != str(fix_reply or ""):
        session.final_message = prev_final
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"review: failed: {type(exc).__name__}")

  await run_gate()
  if await run_anchors():
    if objective_conflict:
      await extra_sweep()
    await run_gate()
  await run_reviewer()
  await run_clause_gate()
  await run_register_gate()
  for _ in range(MAX_FIX_ROUNDS):
    if not time_for(until(CHECK_SHARE / 2)) or not budget_ok():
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
    to_work(
        "A reviewer checked your files and found these"
        f" gaps:\n{verdict}\n\nFix them, then reply with your updated"
        " summary."
    )
    summary = (
        await agent(session, work, TOOLS, WRAP_UP_SEC, final=True) or summary
    )
    await run_gate()
    await run_register_gate()
    await run_register_watch()
  if total is not None and time_for(WRAP_UP_SEC):
    to_work(FINALIZE)
    finalize = await agent(
        session, work, TOOLS, WRAP_UP_SEC, final=True, budget_share=0.9
    )
    await session.log(f"finalize: {finalize[:500]}")
    summary = finalize or summary
  await run_register_watch()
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
