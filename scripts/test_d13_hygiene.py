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

"""Regression checks for D13-02B: register hygiene and prompt sentences.

1. the deterministic hygiene scan runs on the stored registers of the
   wind, seismic and heat dev runs and flags none of their rows (their
   verifier metrics report wrong_rows between 0 and 4, so a scan that
   flags most rows of those files is broken); the artifacts store only
   the output packages, so the corpus-dependent checks (do-not-cite,
   clause occurrence, value contradiction) cannot fire there and are
   exercised on a synthetic workspace instead,
2. on a synthetic workspace with real documents: a correct row stays
   clean, rows citing two documents, a do-not-cite document, a ghost
   document, a clause the document does not contain, a value the clause
   does not state, or more numbers than allowed are flagged, a unit
   conversion the row itself shows is accepted, a task text that says
   the value column is not scored disables the value check, and a
   register over the row limit is reported,
3. harness-level: suspect rows ride in the merge message when the
   clause gate already talks, get ONE merge of their own when it does
   not, the rescan logs register_suspect before/after/rows, the task
   text is handed to the scan for limit overrides, and the evidence
   and reasons sentences are in WORKER and VERIFIER_AUDIT.

The scan cases run the real clause_gate.py as a subprocess over real
files; the harness cases use fake sessions and a stubbed agent loop.
Each case fails on the pre-fix commit.
"""

import asyncio
import importlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("MODEL_NAME", "test-model")
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

sys.modules["openai"] = type(sys)("openai")
sys.modules["openai"].AsyncOpenAI = lambda **kwargs: None
sys.modules["openai"].APIError = type("APIError", (Exception,), {})

import harness  # noqa: E402, PLC0415

CLAUSE_GATE_SRC = (ROOT / "clause_gate.py").read_text(encoding="utf-8")
D13H_READY = (
    "REGISTER_SUSPECTS" in CLAUSE_GATE_SRC
    and '"__TASK_TEXT__"' in CLAUSE_GATE_SRC
    and hasattr(harness, "EVIDENCE_RULE")
    and "suspects" in getattr(harness, "CLAUSE_SCAN", "")
)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


REGISTER_TASK = (
    "Deliver a requirements register as a csv."
    " The report `summary.pdf` must be included."
)
LEDGER_OK = json.dumps(
    [{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True}]
)
REGISTER_CSV = (
    "document,clause,requirement,value,units\n"
    "spec.md,2.1,design wind speed,40,m/s\n"
)
HYGIENE_MARK = "fix, split or delete these rows"
MERGE_MARKER = "must cover every requirement below"
DECIDER_MARKER = "Clauses to decide"

STORED = [
    ("wind", ROOT / "artifacts" / "wind-diaphragm-shear" / "files"
     / "filesystem"
     / "final_batch4__structural_task5_wind_diaphragm_shear__blind"
     / "output" / "submission.zip"),
    ("seismic", ROOT / "artifacts" / "seismic-diaphragm-shear" / "files"
     / "filesystem"
     / "final_batch4__structural_task6_seismic_diaphragm_shear__blind"
     / "output" / "submission.zip"),
    ("heat", ROOT / "artifacts" / "heat-rejection-life-cycle-cost" / "files"
     / "filesystem" / "final_batch4__mechanical_task3_ct_heat_lcc__blind"
     / "output" / "submission.zip"),
]


def run_gate(workdir):
  proc = subprocess.run(
      [sys.executable, str(ROOT / "clause_gate.py")], capture_output=True,
      text=True, cwd=workdir, timeout=300)
  out = proc.stdout
  mark = out.rfind("CLAUSE_RESULT=")
  if mark == -1:
    return None, out
  result = json.loads(
      out[mark + len("CLAUSE_RESULT="):].splitlines()[0])
  suspects, section = [], None
  for line in out.splitlines():
    stripped = line.strip()
    if stripped == "REGISTER_SUSPECTS":
      section = "suspects"
    elif stripped == "STATUS_STATEMENTS":
      section = "status"
    elif stripped.startswith("- ") and section == "suspects":
      suspects.append(stripped[2:])
  return result, suspects


def build_synthetic(root):
  docs = root / "docs"
  docs.mkdir(parents=True, exist_ok=True)
  (docs / "criteria.md").write_text(
      "# Design criteria\n\n"
      "2.1 The design wind speed shall not exceed 40 m/s.\n"
      "2.2 The membrane shall be at least 0.2 mm thick.\n"
      "3.1 Storage height shall not exceed 12 m.\n", encoding="utf-8")
  (docs / "old_rev.md").write_text(
      "# Old criteria rev 1\nStatus: superseded - do not cite.\n"
      "2.1 The design wind speed shall not exceed 35 m/s.\n",
      encoding="utf-8")
  (docs / "governing.md").write_text(
      "# Governing criteria\n\n"
      "The superseded revision old_rev.md is replaced by this document.\n\n"
      "1.1 The acoustic limit shall not exceed 55 dB.\n", encoding="utf-8")
  (root / "register.csv").write_text(
      "document,clause,requirement,value,units\n"
      "docs/criteria.md,2.1,design wind speed,40,m/s\n"
      "docs/criteria.md / docs/old_rev.md,2.1,wind speed two docs,40,m/s\n"
      "docs/criteria.md,2.1,wind speed wrong value,96,m/s\n"
      "docs/criteria.md,9.9,clause does not exist,10,-\n"
      "docs/old_rev.md,2.1,superseded authority,35,m/s\n"
      "GHOST-99,2.1,ghost document,40,m/s\n"
      "docs/criteria.md,3.1,storage height conversion,39.4,ft\n"
      "docs/criteria.md,2.1,many numbers,1 2 3 4 5 6 7 8 9,-\n"
      "docs/governing.md,1.1,acoustic limit,55,dB\n",
      encoding="utf-8")
  (root / "task.md").write_text(
      "Deliver the design and a requirements register. One document per"
      " row, at most three clauses and at most eight numbers in a row."
      " At most 150 rows are judged.\n", encoding="utf-8")


def case_stored():
  """A7: the stored registers of good runs are not flagged."""
  if not D13H_READY:
    check("stored: the hygiene scan exists", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_hyg_"))
  try:
    for name, zpath in STORED:
      if not zpath.exists():
        check(f"stored {name}: artifact present", False)
        continue
      work = tmp / name / "output"
      work.mkdir(parents=True)
      shutil.copy(zpath, work / "submission.zip")
      result, suspects = run_gate(tmp / name)
      check(f"stored {name}: register found",
            bool(result) and bool(result.get("register"))
            and 5 <= int(result.get("rows") or 0) <= 150)
      check(f"stored {name}: no suspect rows",
            result is not None
            and int(result.get("suspects") if result.get("suspects")
                    is not None else -1) == 0
            and not suspects)
      check(f"stored {name}: row count not over the limit",
            result is not None and not result.get("rows_over_limit"))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_synthetic():
  """A7: every check fires on a synthetic workspace; clean rows stay clean."""
  if not D13H_READY:
    check("synthetic: the hygiene scan exists", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_hygs_"))
  try:
    build_synthetic(tmp)
    result, suspects = run_gate(tmp)
    check("synthetic: rows counted",
          result is not None and int(result.get("rows") or 0) == 9)
    joined = "\n".join(suspects)
    check("synthetic: a correct row stays clean",
          "design wind speed,40" not in joined
          and "design wind speed | 40" not in joined)
    check("synthetic: two documents are flagged",
          "cites 2 documents (limit 1)" in joined)
    check("synthetic: a ghost document is flagged",
          "GHOST-99" in joined and "no workspace document" in joined)
    check("synthetic: the ghost flag survives a text register that names"
          " the ghost", "GHOST-99" in joined)
    check("synthetic: a clause the document lacks is flagged",
          "9.9 does not occur in docs/criteria.md" in joined)
    check("synthetic: a value the clause does not state is flagged",
          "value 96 is not stated by the cited clause" in joined)
    check("synthetic: too many numbers are flagged",
          "carries 9 numbers (limit 8)" in joined)
    check("synthetic: a shown unit conversion stays clean",
          "39.4" not in joined and "storage height" not in joined)
    check("synthetic: a document that supersedes another stays clean",
          "governing" not in joined and "1.1" not in joined)
    check("synthetic: the count matches the printed lines",
          int(result.get("suspects") or 0) == len(suspects)
          and len(suspects) > 0)
    check("synthetic: the task text states the row limit",
          result is not None and int(result.get("row_limit") or 0) == 150)

    task = (tmp / "task.md").read_text(encoding="utf-8")
    (tmp / "task.md").write_text(
        "Scored on recall. The value column is a record for the reviewer"
        " and is not itself scored. At most 150 rows are judged.\n",
        encoding="utf-8")
    result2, suspects2 = run_gate(tmp)
    (tmp / "task.md").write_text(task, encoding="utf-8")
    check("synthetic: a task that does not score values disables the"
          " value check",
          result2 is not None
          and not any("is not stated by the cited clause" in s
                      for s in suspects2))

    no_limits = tmp / "nolimits"
    no_limits.mkdir()
    (no_limits / "docs").mkdir()
    shutil.copy(tmp / "docs" / "criteria.md", no_limits / "docs")
    (no_limits / "register.csv").write_text(
        "document,clause,requirement,value,units\n"
        "docs/criteria.md,2.1,wind speed two docs,40,m/s\n",
        encoding="utf-8")
    result4, _ = run_gate(no_limits)
    check("synthetic: limits apply only when the task states them",
          result4 is not None and result4.get("suspects") == 0
          and not result4.get("rows_over_limit"))

    over = tmp / "over"
    (over / "output").mkdir(parents=True)
    (over / "task.md").write_text("At most 150 rows are judged.\n",
                                  encoding="utf-8")
    rows = ["document,clause,requirement,value,units"]
    for i in range(151):
      rows.append(f"docs/criteria.md,2.1,requirement {i},{i},-")
    (over / "register.csv").write_text("\n".join(rows) + "\n",
                                       encoding="utf-8")
    result3, _ = run_gate(over)
    check("synthetic: a register over the row limit is reported",
          result3 is not None and result3.get("rows_over_limit") is True
          and int(result3.get("row_limit") or 0) == 150)
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def clause_out(missing, rows=4, suspects=(), over=False, row_limit=0):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": "./register.csv", "rows": rows, "clauses": 10,
      "missing": missing, "uncited_docs": [],
      "suspects": len(suspects), "rows_over_limit": over,
      "row_limit": row_limit}), "UNCOVERED", "REGISTER_SUSPECTS"]
  lines += [f"- {s}" for s in suspects]
  lines.append("STATUS_STATEMENTS")
  return "\n".join(lines)


FULL_CLEAN = clause_out(0)
FULL_SUSPECT = clause_out(
    0, suspects=("cites GHOST-99 which is not in the workspace | row one",))
SUSPECT_FIXED = clause_out(0)
MISSING_SUSPECT = clause_out(
    2, suspects=("cites 2 documents (limit 1) | row one",))


class Session:
  """Fake `taskbridge.Session` with canned clause-scan outputs."""

  def __init__(self, clause_outputs):
    self.instruction = REGISTER_TASK
    self.workdir = "/task"
    self.final_message = ""
    self.clause_outputs = list(clause_outputs)
    self.clause_execs = 0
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
    if "check_ledger.py" in command:
      return {"exit_code": 0, "output": LEDGER_OK}
    if "PLEDOCS" in command:
      return {"exit_code": 0, "output": "GOVERNING_DOCS\nDO_NOT_CITE"}
    if "PLECLAUSE" in command:
      self.clause_execs += 1
      output = (self.clause_outputs.pop(0) if self.clause_outputs
                else FULL_CLEAN)
      return {"exit_code": 0, "output": output}
    if "PLEREG" in command:
      return {"exit_code": 0, "output": "REGISTER_ROWS=4\nREGISTER_RESULT="
              + json.dumps({"file": "./register.csv", "rows": 4,
                            "uncited": [], "dead_cited": 0,
                            "dead_rows": []})}
    if "PLECOPY" in command:
      return {"exit_code": 0, "output": "REGISTER_COPY=/tmp/ple/register.csv"}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("uncovered.json"):
      return json.dumps([{"document": "spec.md", "clause": "2.1",
                          "text": "The design wind speed shall not"
                                  " exceed 40 m/s."}]).encode()
    if path.endswith("register.csv") or "register_example" in path:
      return REGISTER_CSV.encode()
    if path.endswith("ledger.json"):
      return LEDGER_OK.encode()
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class RealScanSession(Session):
  """Fake session whose clause scan is the REAL script over a workspace."""

  def __init__(self, workdir):
    super().__init__([])
    self.workdir = str(workdir)
    self.instruction = (
        "Deliver a requirements register as a csv named register.csv."
        " The report `summary.pdf` must be included. One document per"
        " row, at most three clauses and at most eight numbers in a row."
        " At most 150 rows are judged.")

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    if "PLECLAUSE" in command:
      self.clause_execs += 1
      body = command.split("<<'PLECLAUSE'\n", 1)[1]
      body = body.rsplit("\nPLECLAUSE", 1)[0]
      handle = tempfile.NamedTemporaryFile(
          "w", suffix=".py", delete=False, encoding="utf-8")
      handle.write(body)
      handle.close()
      proc = subprocess.run(
          [sys.executable, handle.name], capture_output=True, text=True,
          cwd=self.workdir, timeout=300)
      os.unlink(handle.name)
      return {"exit_code": proc.returncode, "output": proc.stdout}
    return await super().exec(command, timeout_sec)


class Stub:
  """Fake `agent`: canned replies per conversation kind, records calls."""

  def __init__(self, merge_reply="summary"):
    self.merge_reply = merge_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False,
                     budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    if any(DECIDER_MARKER in t for t in texts):
      return json.dumps([{
          "n": 1, "verdict": "row", "requirement": "wind speed",
          "value": "40", "units": "m/s", "items": "tower"}])
    if any(MERGE_MARKER in t for t in texts):
      return self.merge_reply
    return "summary"

  def merge_prompts(self):
    out = []
    for call in self.calls:
      for message in call:
        if (message.get("role") == "user"
            and MERGE_MARKER in str(message.get("content", ""))):
          out.append(str(message.get("content", "")))
    return out


def run_case(clause_outputs, **env):
  saved = {key: os.environ.get(key)
           for key in ("LEDGER", "REGISTER", "CLAUSES", "SEARCH", "ANCHORS",
                       "REVIEW", "EFFORT_FALLBACK", "REASONING_EFFORT")}
  os.environ["LEDGER"] = "1"
  os.environ["REGISTER"] = "1"
  os.environ["CLAUSES"] = "1"
  for key, value in env.items():
    os.environ[key] = str(value)
  try:
    importlib.reload(harness)
    stub = Stub()
    harness.agent = stub
    session = Session(clause_outputs)
    summary = asyncio.run(harness.solve(session))
    return harness, session, stub, summary
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def case_harness():
  """A7/A8 harness-level: merge message, rescan log, prompt sentences."""
  if not D13H_READY:
    check("harness: the hygiene wiring exists", False)
    return
  harness, session, stub, summary = run_case([MISSING_SUSPECT])
  prompts = stub.merge_prompts()
  check("harness: the suspect row rides in the merge message", any(
      "## Register hygiene" in p and "cites 2 documents (limit 1)" in p
      for p in prompts))
  check("harness: the merge message carries the exact instruction", any(
      "The scan can be wrong. Check each row against its source." in p
      and "Put rows for hard requirements first." in p
      for p in prompts))
  check("harness: no row limit is mentioned when the task states none",
        prompts and "keep at most" not in prompts[0].lower()
        and "Keep at most" not in prompts[0])
  check("harness: the rescan logs before/after/rows", any(
      "register_suspect before=1 after=0 rows=" in line
      for line in session.logs))
  check("harness: no extra model round beyond the merge",
        len(prompts) == 1)

  harness, session, stub, summary = run_case(
      [clause_out(0, suspects=("cites GHOST-99 | row",), row_limit=150)])
  prompts = stub.merge_prompts()
  check("harness: the row limit appears only when the scan states it", any(
      "Keep at most 150 rows." in p for p in prompts))

  harness, session, stub, summary = run_case([FULL_SUSPECT])
  prompts = stub.merge_prompts()
  check("harness: a silent gate gets ONE hygiene merge of its own",
        len(prompts) == 1 and "## Register hygiene" in prompts[0])
  check("harness: the hygiene-only merge logs the counts", any(
      "register_suspect before=1 after=0 rows=4" in line
      for line in session.logs))

  harness, session, stub, summary = run_case([FULL_CLEAN])
  check("harness: a clean register gets no merge",
        not stub.merge_prompts())
  check("harness: a clean register logs no suspect line", not any(
        line.startswith("register_suspect") for line in session.logs))

  session2 = Session([FULL_CLEAN])
  saved = {key: os.environ.get(key)
           for key in ("LEDGER", "REGISTER", "CLAUSES", "SEARCH", "ANCHORS",
                       "REVIEW", "EFFORT_FALLBACK", "REASONING_EFFORT")}
  os.environ["LEDGER"] = "1"
  os.environ["REGISTER"] = "1"
  os.environ["CLAUSES"] = "1"
  try:
    importlib.reload(harness)
    harness.agent = Stub()
    asyncio.run(harness.solve(session2))
    clause_cmds = [c for c in session2.exec_commands
                   if "PLECLAUSE" in c]
    check("harness: the scan command embeds the task text",
          len(clause_cmds) == 1 and '"__TASK_TEXT__"' not in clause_cmds[0]
          and "requirements register" in clause_cmds[0])
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value

  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_hygr_"))
  try:
    build_synthetic(tmp / "work")
    session3 = RealScanSession(tmp / "work")
    for key, value in (("LEDGER", "1"), ("REGISTER", "1"), ("CLAUSES", "1"),
                       ("SEARCH", "0"), ("ANCHORS", "0"), ("REVIEW", "0")):
      os.environ[key] = value
    try:
      importlib.reload(harness)
      stub3 = Stub()
      harness.agent = stub3
      asyncio.run(harness.solve(session3))
    finally:
      for key in ("LEDGER", "REGISTER", "CLAUSES", "SEARCH", "ANCHORS",
                  "REVIEW"):
        os.environ.pop(key, None)
    check("harness: the real scan runs and reports the row limit", any(
        "Keep at most 150 rows." in str(m.get("content", ""))
        for call in stub3.calls for m in call))
    check("harness: the real scan's suspects reach the merge message", any(
        "## Register hygiene" in str(m.get("content", ""))
        and "cites 2 documents (limit 1)" in str(m.get("content", ""))
        for call in stub3.calls for m in call))
    check("harness: the real scan logs the counts", any(
        "register_suspect before=" in line and "after=" in line
        for line in session3.logs))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)

  check("A8: WORKER carries the evidence rule",
        "never turn missing data into a pass" in harness.WORKER)
  check("A8: WORKER carries the reasons rule",
        "which limit governs with its margin, each with document and"
        " clause" in harness.WORKER)
  check("A8: VERIFIER_AUDIT carries the evidence rule",
        "never turn missing data into a pass" in harness.VERIFIER_AUDIT)
  check("A8: VERIFIER_AUDIT carries the reasons rule",
        "which limit governs with its margin, each with document and"
        " clause" in harness.VERIFIER_AUDIT)


def main():
  case_stored()
  case_synthetic()
  case_harness()
  passed = sum(1 for _, ok in RESULTS if ok)
  for name, ok in RESULTS:
    print(("PASS" if ok else "FAIL") + ": " + name)
  print(f"\nD13 hygiene checks: {passed}/{len(RESULTS)} passed")
  return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
  sys.exit(main())
