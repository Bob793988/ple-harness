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

"""Regression checks for D13-B: the reviewer gate for written deliverables.

1. the gate runs once, after the anchors step, only when
   /tmp/ple/space.json is missing, REVIEW=1, and time and budget allow;
2. a blind reviewer (BlindSession, READ_ONLY) lists claims with exact
   quotes; harness code verifies each quote for real (the embedded scan
   scripts run as subprocesses over real files): a quote from a real
   markdown document or the task text is verified, a quote from a real
   image-only PDF (pdftotext finds no text) is kept as unverified, a
   quote from a missing document is dropped,
3. the worker answers COVERED/FIXED/REJECTED per kept item; the verdict
   list never becomes the final message,
4. COVERED/FIXED numbers must occur in the deliverables or the summary
   (0.5% tolerance, thousands separators ignored, real scan run);
   missing verdicts, and COVERED items whose numbers exist nowhere, are
   re-asked exactly once, and the re-ask reply can become the summary
   (over 200 characters),
5. an unparseable reviewer reply is logged and the run goes on; the gate
   never raises and never blocks delivery.

Each case fails on main and passes after the fix. The scan scripts run
for real over real files; the solve-level cases use fake sessions and a
stubbed agent loop.
"""

import asyncio
import importlib
import io
import json
import os
import time
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import types
import zipfile

os.environ.setdefault("MODEL_NAME", "test-model")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class _FakeClient:
  def __init__(self, **kwargs):
    pass


class _APIError(Exception):
  def __init__(self, status_code=None):
    super().__init__(f"status {status_code}")
    self.status_code = status_code


sys.modules["openai"] = types.SimpleNamespace(
    AsyncOpenAI=_FakeClient, APIError=_APIError
)

import harness  # noqa: E402, PLC0415

D13B_READY = hasattr(harness, "REVIEWER") and "REVIEW_VERIFY=" in getattr(
    harness, "REVIEW_SCAN", ""
)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


TASK = (
    "Deliver the least-cost design as `design.pdf`. The design wind speed"
    " shall not exceed 40 m/s per the criteria document."
)
LEDGER_OK = json.dumps(
    [{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True}]
)
CANDIDATES = "1. docs/spec.md:1: The design wind speed shall not exceed 40 m/s.\n"
UNCOVERED = [{"document": "spec.md", "clause": "2.1",
              "text": "The design wind speed shall not exceed 40 m/s."}]
SPEC_TEXT = (
    "# Criteria\n\nThe design wind speed shall not exceed 40 m/s.\n"
    "The total project cost is 1,234.5 thousand USD.\n"
    "The membrane shall be at least 0.2 mm thick.\n"
)
WIND_QUOTE = "The design wind speed shall not exceed 40 m/s"
COST_QUOTE = "The total project cost is 1,234.5 thousand USD"
TASK_QUOTE = "Deliver the least-cost design as `design.pdf`"

REVIEWER_MARK = "You prepare the marking sheet"
ASK_MARK = "An independent reviewer who has not seen your work expects"
REASK_MARK = "The reviewer gate is missing answers"


def items_json(*items):
  return json.dumps(list(items))


ITEM_WIND = {
    "n": 1, "item": "wind speed 40 m/s", "doc": "spec.md",
    "quote": WIND_QUOTE, "numbers": [40]}
ITEM_COST = {
    "n": 2, "item": "total cost 1234.5k", "doc": "spec.md",
    "quote": COST_QUOTE, "numbers": [1234.5]}
ITEM_TASK = {
    "n": 3, "item": "deliverable named design.pdf", "doc": "task.md",
    "quote": TASK_QUOTE, "numbers": []}


def build_scan_dir(root):
  root = pathlib.Path(root)
  (root / "docs").mkdir(parents=True, exist_ok=True)
  (root / "spec.md").write_text(SPEC_TEXT, encoding="utf-8")
  from PIL import Image

  img = Image.new("RGB", (900, 700), (240, 240, 240))
  img.save(root / "scanned.pdf", "PDF")
  return root


class Canned:
  """Sequential canned outputs; the last one repeats."""

  def __init__(self, outputs):
    self.outputs = list(outputs)
    self.i = 0

  def next(self):
    value = self.outputs[min(self.i, len(self.outputs) - 1)]
    self.i += 1
    return value


class Session:
  """Fake `taskbridge.Session`; runs the real scan scripts on real files."""

  def __init__(self, instruction=TASK, scan_dir=None, space=None,
               reviewer_outputs=None, num_outputs=None):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.space = space
    self.reviewer_outputs = Canned(list(reviewer_outputs or []))
    self.num_outputs = Canned(list(num_outputs or []))
    self.scan_dir = str(scan_dir)
    self.exec_commands = []
    self.written = {}
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *args):
    pass

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    for tag, canned in (("PLEREVQ", self.reviewer_outputs),
                        ("PLEREVN", self.num_outputs)):
      if f"<<'{tag}'" in command:
        if canned.outputs:
          return {"exit_code": 0, "output": canned.next()}
        body = command.split(f"<<'{tag}'\n", 1)[1]
        body = body.rsplit(f"\n{tag}", 1)[0]
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".py", delete=False, encoding="utf-8")
        handle.write(body)
        handle.close()
        proc = subprocess.run(
            [sys.executable, handle.name], capture_output=True, text=True,
            cwd=self.scan_dir, timeout=180)
        os.unlink(handle.name)
        return {"exit_code": proc.returncode, "output": proc.stdout}
    if "check_ledger.py" in command:
      return {"exit_code": 0, "output": LEDGER_OK}
    if "PLEDOCS" in command:
      return {"exit_code": 0, "output": "GOVERNING_DOCS\n- spec.md (5 limit"
                                        " lines)\nDO_NOT_CITE"}
    if "PLECLAUSE" in command:
      return {"exit_code": 0, "output":
              "CLAUSE_RESULT=" + json.dumps({
                  "register": None, "rows": 0, "clauses": 0, "missing": 0,
                  "uncited_docs": []}) + "\nUNCOVERED\nSTATUS_STATEMENTS"}
    if "PLEREG" in command:
      return {"exit_code": 0, "output": "REGISTER_ROWS=0\nREGISTER_RESULT="
              + json.dumps({"file": None, "rows": 0, "uncited": [],
                            "dead_cited": 0, "dead_rows": []})}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("space.json"):
      if self.space is None:
        raise RuntimeError("missing file")
      return json.dumps(self.space).encode()
    if path.endswith("uncovered.json"):
      return json.dumps(UNCOVERED).encode()
    if path.endswith("candidates.txt"):
      return CANDIDATES.encode()
    if path.endswith("ledger.json"):
      return LEDGER_OK.encode()
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class Stub:
  """Fake `agent`: replies per conversation kind, records everything."""

  def __init__(self, reviewer_reply=None, verdict_reply="1: COVERED",
               reask_reply=""):
    self.reviewer_reply = reviewer_reply or items_json(
        ITEM_WIND, ITEM_COST, ITEM_TASK)
    self.verdict_reply = verdict_reply
    self.reask_reply = reask_reply or (
        "2: FIXED\nI rebuilt the section as asked. " + "Detail " * 40)
    self.calls = []
    self.reviewer_prompts = []
    self.ask_prompts = []
    self.reask_prompts = []

  async def __call__(self, session, messages, tools, until, final=False,
                     budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    if REVIEWER_MARK in texts[0]:
      self.reviewer_prompts.append(texts[-1])
      return self.reviewer_reply
    if ASK_MARK in texts[-1]:
      self.ask_prompts.append(texts[-1])
      return self.verdict_reply
    if REASK_MARK in texts[-1]:
      self.reask_prompts.append(texts[-1])
      return self.reask_reply
    if "FINAL CHECK BEFORE TIME RUNS OUT" in texts[-1]:
      return ""
    if "check an engineer" in texts[0] or "audit whether" in texts[0]:
      return "PASS"
    return "summary"


DEFAULT_ENV = {"LEDGER": "0", "REGISTER": "0", "CLAUSES": "0",
               "SEARCH": "0", "ANCHORS": "0", "REVIEW": "1",
               "EFFORT_FALLBACK": "1", "REASONING_EFFORT": "high"}


def run_case(session, stub, **env):
  saved = {key: os.environ.get(key) for key in DEFAULT_ENV}
  os.environ.update({key: str(value) for key, value in DEFAULT_ENV.items()})
  os.environ.update({key: str(value) for key, value in env.items()})
  try:
    importlib.reload(harness)
    harness.agent = stub
    return asyncio.run(harness.solve(session))
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def case_gate_flow():
  """Fixes 1-4: the full happy path on real files."""
  if not D13B_READY:
    check("1: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13r_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    session = Session(scan_dir=scan_dir)
    stub = Stub(verdict_reply="1: COVERED\n2: COVERED\n3: COVERED")
    result = run_case(session, stub)
    check("1: the blind reviewer is asked once",
          len(stub.reviewer_prompts) == 1)
    check("1: the reviewer prompt carries the task",
          stub.reviewer_prompts and "least-cost" in stub.reviewer_prompts[0])
    check("1: the quotes are verified for real", any(
        "review: items=3 kept=3 dropped=0 unverified=0" in line
        for line in session.logs))
    check("1: the ask message carries all kept items with quotes and"
          " numbers", stub.ask_prompts
          and all(marker in stub.ask_prompts[0] for marker in
                  ("1. wind speed 40 m/s", "2. total cost 1234.5k",
                   "3. deliverable named design.pdf", WIND_QUOTE,
                   "numbers: [40]", "[1234.5]")))
    check("1: a quote from the task text is verified", any(
        "3. deliverable named design.pdf" in text
        for text in stub.ask_prompts))
    check("1: the numbers are found by the real scan", any(
        "review: verdicts=3 failing=0" in line for line in session.logs))
    check("1: no re-ask when every verdict carries its numbers",
          not stub.reask_prompts)
    check("1: the verdict list never becomes the final message",
          result != "1: COVERED\n2: COVERED\n3: COVERED")

    session = Session(scan_dir=scan_dir)
    stub = Stub(verdict_reply="1: COVERED\n2: COVERED\n3: COVERED")
    run_case(session, stub)
    summary_texts = [
        str(m.get("content", "")) for call in stub.calls
        for m in call if m.get("role") == "user"
    ]
    check("1: the worker is asked through the work conversation", any(
        ASK_MARK in text for text in summary_texts))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_scanned_and_dropped():
  """Fix 2: scanned PDFs kept unverified; unverifiable quotes dropped."""
  if not D13B_READY:
    check("2: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13s_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    item_scan = {
        "n": 2, "item": "a scanned sheet claim", "doc": "scanned.pdf",
        "quote": "words that appear only in the scan", "numbers": []}
    item_missing = {
        "n": 3, "item": "an invented claim", "doc": "nope.md",
        "quote": "a quote that exists nowhere at all in the corpus",
        "numbers": []}
    session = Session(scan_dir=scan_dir)
    stub = Stub(
        reviewer_reply=items_json(ITEM_WIND, item_scan, item_missing),
        verdict_reply="1: COVERED\n2: COVERED\n3: REJECTED, wrong")
    run_case(session, stub)
    check("2: the scan keeps the scanned pdf and drops the invented quote",
          any("review: items=3 kept=2 dropped=1 unverified=1" in line
              for line in session.logs))
    check("2: the unverified item is marked in the ask message",
          stub.ask_prompts and "unverified quote" in stub.ask_prompts[0]
          and "2. a scanned sheet claim" in stub.ask_prompts[0])
    check("2: the dropped item never reaches the worker", stub.ask_prompts
          and "an invented claim" not in stub.ask_prompts[0])
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_reask():
  """Fix 4: missing verdicts or numbers are re-asked exactly once."""
  if not D13B_READY:
    check("3: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13a_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    session = Session(scan_dir=scan_dir)
    stub = Stub(verdict_reply="1: COVERED\n3: COVERED")
    result = run_case(session, stub)
    check("3: a COVERED item with missing numbers fails", any(
        "review: verdicts=2 failing=1" in line for line in session.logs))
    check("3: the failing item is re-asked once",
          len(stub.reask_prompts) == 1 and "2. total cost 1234.5k"
          in stub.reask_prompts[0])
    check("3: the re-ask reply becomes the summary",
          "rebuilt the section" in (result or "") and "2: FIXED" not in result)

    session = Session(scan_dir=scan_dir)
    stub = Stub(verdict_reply="2: COVERED")
    run_case(session, stub)
    check("3: a missing verdict fails too", any(
        "review: verdicts=1 failing=2" in line for line in session.logs))
    check("3: both failing items are named in the re-ask", any(
        "1. wind speed 40 m/s" in text
        and "3. deliverable named design.pdf" in text
        for text in stub.reask_prompts))

    ghost = {"n": 1, "item": "wind speed 40 m/s", "doc": "spec.md",
             "quote": WIND_QUOTE, "numbers": [777]}
    session = Session(scan_dir=scan_dir)
    stub = Stub(reviewer_reply=items_json(ghost, ITEM_COST, ITEM_TASK),
                verdict_reply="1: COVERED\n2: COVERED\n3: COVERED")
    run_case(session, stub)
    check("3: a COVERED item whose numbers exist nowhere fails", any(
        "review: verdicts=3 failing=1" in line for line in session.logs))
    check("3: only the numberless item is re-asked", stub.reask_prompts
          and "1. wind speed 40 m/s" in stub.reask_prompts[0]
          and "2. total cost" not in stub.reask_prompts[0])

    session = Session(scan_dir=scan_dir)
    stub = Stub(verdict_reply="1: COVERED\n2: COVERED\n3: COVERED")
    run_case(session, stub)
    check("3: full verdicts mean no re-ask", not stub.reask_prompts)
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_skips():
  """Fix 1: the gate skips on space.json, REVIEW=0, and bad replies."""
  if not D13B_READY:
    check("4: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13k_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    session = Session(scan_dir=scan_dir, space={"problems": []})
    stub = Stub()
    run_case(session, stub)
    check("4: a searched design space skips the gate",
          not stub.reviewer_prompts and not stub.ask_prompts)

    session = Session(scan_dir=scan_dir)
    stub = Stub()
    run_case(session, stub, REVIEW="0")
    check("4: REVIEW=0 skips the gate",
          not stub.reviewer_prompts and not stub.ask_prompts)

    session = Session(scan_dir=scan_dir)
    stub = Stub(reviewer_reply="I cannot reply with JSON, sorry.")
    run_case(session, stub)
    check("4: an unparseable reviewer reply is logged and the run goes on",
          any("review: no items" in line for line in session.logs)
          and not stub.ask_prompts)

    session = Session(scan_dir=scan_dir)
    stub = Stub(reviewer_reply=items_json(ITEM_WIND))
    summary = run_case(session, stub)
    check("4: the gate never blocks delivery", bool(summary))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_scripts():
  """The embedded scripts run for real: verification and number rules."""
  if not D13B_READY:
    check("5: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13x_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")

    def run(script, **repl):
      body = script
      for key, value in repl.items():
        body = body.replace(key, value)
      handle = tempfile.NamedTemporaryFile(
          "w", suffix=".py", delete=False, encoding="utf-8")
      handle.write(body)
      handle.close()
      proc = subprocess.run(
          [sys.executable, handle.name], capture_output=True, text=True,
          cwd=str(scan_dir), timeout=180)
      os.unlink(handle.name)
      assert proc.returncode == 0, proc.stderr
      return proc.stdout

    out = run(harness.REVIEW_SCAN,
              __ITEMS__=items_json(
                  ITEM_WIND,
                  {"n": 2, "item": "task quote", "doc": "task.md",
                   "quote": TASK_QUOTE, "numbers": []},
                  {"n": 3, "item": "scan quote", "doc": "scanned.pdf",
                   "quote": "only in the scan image", "numbers": []},
                  {"n": 4, "item": "wrong quote", "doc": "spec.md",
                   "quote": "this sentence is not in the document anywhere",
                   "numbers": []}),
              __TASK__=json.dumps(TASK))
    states = {entry["n"]: entry["state"] for entry in json.loads(
        out[out.rfind("REVIEW_VERIFY=") + len("REVIEW_VERIFY="):])["items"]}
    check("5: a real document quote verifies", states[1] == "verified")
    check("5: a task-text quote verifies", states[2] == "verified")
    check("5: a scanned pdf quote is kept unverified",
          states[3] == "unverified")
    check("5: a quote that exists nowhere is dropped",
          states[4] == "dropped")

    out = run(harness.REVIEW_NUMSCAN,
              __NUMBERS__=json.dumps([1234.5, 40, 1000, 0]),
              __TEXT__=json.dumps("summary mentions 40 m/s"),
              __MARKER__="None")
    result = json.loads(
        out[out.rfind("REVIEW_NUMBERS=") + len("REVIEW_NUMBERS="):])
    check("5: a number with a thousands separator matches", 1234.5
          in result["found"])
    check("5: the summary text counts as a source", 40 in result["found"])
    check("5: the 0.5% tolerance holds", 1000 not in result["found"]
          and 0 in result["missing"])

    (scan_dir / "output").mkdir(exist_ok=True)
    old = scan_dir / "source_note.md"
    old.write_text("The old criteria report states a span of 555 m.",
                   encoding="utf-8")
    os.utime(old, (1000000, 1000000))
    marker = scan_dir / "started.marker"
    marker.write_text("", encoding="utf-8")
    os.utime(marker, (time.time() - 10, time.time() - 10))
    with zipfile.ZipFile(scan_dir / "output" / "submission.zip", "w") as z:
      z.writestr("summary.md", "The delivered design mass is 777 kg.")
    out = run(harness.REVIEW_NUMSCAN,
              __NUMBERS__=json.dumps([555, 777]),
              __TEXT__=json.dumps(""),
              __MARKER__=json.dumps(str(marker)))
    result = json.loads(
        out[out.rfind("REVIEW_NUMBERS=") + len("REVIEW_NUMBERS="):])
    check("6: a number only in a source file is reported missing",
          555 in result["missing"])
    check("6: a number inside output/submission.zip is found",
          777 in result["found"])
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_string_numbers():
  """Fix 8 (R8): numbers arriving as strings are kept."""
  if not D13B_READY:
    check("7: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13n_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    str_item = {
        "n": 1, "item": "wind speed and cost", "doc": "spec.md",
        "quote": WIND_QUOTE, "numbers": ["40", "1,234.5", "3.2 kV"]}
    session = Session(scan_dir=scan_dir)
    stub = Stub(reviewer_reply=items_json(str_item),
                verdict_reply="1: COVERED")
    run_case(session, stub)
    check("7: string numbers are parsed into the ask message",
          stub.ask_prompts and "[40, 1234.5, 3.2]" in stub.ask_prompts[0])
    check("7: a string number that exists nowhere fails the item", any(
        "review: verdicts=1 failing=1" in line for line in session.logs))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_verdict_summary():
  """Fix 9 (R9): the summary behind the verdict lines is kept and cleaned."""
  if not D13B_READY:
    check("8: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13v_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    long_summary = "Updated summary of all deliverables. " + "Word " * 40
    session = Session(scan_dir=scan_dir)
    stub = Stub(
        verdict_reply="1: COVERED\n2: COVERED\n3: COVERED\n" + long_summary)
    result = run_case(session, stub)
    check("8: a long summary after the verdict lines becomes the summary",
          "Updated summary" in (result or "") and "1: COVERED" not in result)

    session = Session(scan_dir=scan_dir)
    stub = Stub(verdict_reply="1: COVERED\n3: COVERED",
                reask_reply="2: FIXED\nI rebuilt the section as asked. "
                            + "Detail " * 40)
    result = run_case(session, stub)
    check("8: the re-ask reply is cleaned before it becomes the summary",
          "rebuilt the section" in (result or "") and "2: FIXED" not in result)
    check("8: session.final_message carries no verdict lines either",
          "2: FIXED" not in str(session.final_message or ""))

    # S1b (D14): a re-ask reply that holds only verdict lines must put the
    # pre-re-ask final message back, not an empty or short text
    session = Session(scan_dir=scan_dir)
    session.final_message = "The real summary from before the gate."
    stub = Stub(verdict_reply="1: COVERED\n3: COVERED",
                reask_reply="2: FIXED\n2: FIXED again\n2: FIXED once more")
    result = run_case(session, stub)
    check("9: a verdict-only re-ask reply restores the earlier final message",
          session.final_message == "The real summary from before the gate."
          and "2: FIXED" not in (result or ""))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def run_embedded(script, cwd, **repl):
  """Writes an embedded harness script to a file and runs it in `cwd`."""
  body = script
  for key, value in repl.items():
    body = body.replace(key, value)
  handle = tempfile.NamedTemporaryFile(
      "w", suffix=".py", delete=False, encoding="utf-8")
  handle.write(body)
  handle.close()
  proc = subprocess.run(
      [sys.executable, handle.name], capture_output=True, text=True,
      cwd=str(cwd), timeout=180)
  os.unlink(handle.name)
  assert proc.returncode == 0, proc.stderr
  return proc.stdout


def case_docx_member():
  """Fix S1a (D14): a real .docx member of a real zip is read."""
  if not D13B_READY:
    check("10: the reviewer gate exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13d_"))
  try:
    scan_dir = build_scan_dir(tmp / "scan")
    (scan_dir / "output").mkdir(exist_ok=True)
    marker = scan_dir / "started.marker"
    marker.write_text("", encoding="utf-8")
    # keep the marker strictly older than the deliverables (coarse mtimes)
    os.utime(marker, (time.time() - 10, time.time() - 10))
    docx_buffer = io.BytesIO()
    with zipfile.ZipFile(docx_buffer, "w", zipfile.ZIP_DEFLATED) as docx:
      docx.writestr(
          "[Content_Types].xml",
          "<?xml version=\"1.0\"?><Types/>")
      docx.writestr(
          "word/document.xml",
          "<?xml version=\"1.0\"?><w:document><w:body>"
          "<w:p><w:r><w:t>The delivered mass is 888 kg.</w:t></w:r></w:p>"
          "</w:body></w:document>")
    with zipfile.ZipFile(scan_dir / "output" / "submission.zip", "w") as z:
      z.writestr("memo.docx", docx_buffer.getvalue())
    out = run_embedded(harness.REVIEW_NUMSCAN, scan_dir,
                       __NUMBERS__=json.dumps([888]),
                       __TEXT__=json.dumps(""),
                       __MARKER__=json.dumps(str(marker)))
    result = json.loads(
        out[out.rfind("REVIEW_NUMBERS=") + len("REVIEW_NUMBERS="):])
    check("10: a number inside a docx member of submission.zip is found",
          888 in result["found"])
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def main():
  case_gate_flow()
  case_scanned_and_dropped()
  case_reask()
  case_skips()
  case_scripts()
  case_string_numbers()
  case_verdict_summary()
  case_docx_member()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS" if ok else "FAIL") + f": {name}")
  total, passed = len(RESULTS), len(RESULTS) - len(failed)
  print(f"\nD13 reviewer checks: {passed}/{total} passed")
  return 0 if not failed else 1


if __name__ == "__main__":
  sys.exit(main())
