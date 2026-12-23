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

"""Unit-style checks for the D9-B clause coverage gate.

Synthetic files only, no real task content. Part 1 runs clause_gate.py's
main() on synthetic workspaces (csv / xlsx inline and shared strings /
register inside a zip / .ifc / no_requirements.json). Part 2 runs
harness.solve() with fake sessions: M == 0 -> no repair round, still
missing -> at most 2 rounds, scan crash -> the run continues, the repair
reply never replaces the summary, CLAUSES=0 -> the gate does not run.

harness.py is reloaded per case because CLAUSES and MARGIN are read at
import time.
"""

import asyncio
import contextlib
import importlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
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


sys.modules.setdefault(
    "openai", types.SimpleNamespace(AsyncOpenAI=_FakeClient)
)

spec = importlib.util.spec_from_file_location(
    "clause_gate", ROOT / "clause_gate.py"
)
clause_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clause_gate)

NO_REQ = pathlib.Path("/tmp/ple/no_requirements.json")

DOC = """1 Scope
This specification covers the truss.
2 Design criteria
2.1 Wind speed
The design wind speed shall not exceed 40 m/s.
2.2 Load combinations
Loads shall be combined per the governing table.
2.3 Deflection limits
Deflection shall not exceed span over 250.
1.2 35.6 0.84
"""

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def write_doc(path="spec.md"):
  with open(path, "w", encoding="utf-8") as h:
    h.write(DOC)


def write_register_csv(rows=(("spec.md", "2.1", "wind speed"),)):
  with open("requirements_register.csv", "w", encoding="utf-8") as h:
    h.write("document,clause,requirement\n")
    for row in rows:
      h.write(",".join(row) + "\n")


def xlsx_bytes(cells, shared=None):
  """Builds a minimal xlsx; `cells` maps cell ref to text or shared index."""
  sheet = [
      '<?xml version="1.0"?>',
      '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
  ]
  rows = {}
  for ref, value in cells.items():
    letter = "".join(c for c in ref if c.isalpha())
    number = "".join(c for c in ref if c.isdigit())
    rows.setdefault(number, []).append((letter, value))
  for number in sorted(rows, key=int):
    sheet.append(f'<row r="{number}">')
    for letter, value in sorted(rows[number]):
      if isinstance(value, int):
        sheet.append(
            f'<c r="{letter}{number}" t="s"><v>{value}</v></c>'
        )
      else:
        sheet.append(
            f'<c r="{letter}{number}" t="inlineStr"><is><t>{value}</t></is></c>'
        )
    sheet.append("</row>")
  sheet.append("</worksheet>")
  names = ["xl/worksheets/sheet1.xml"]
  contents = ['\n'.join(sheet)]
  if shared is not None:
    names.append("xl/sharedStrings.xml")
    body = "".join(f"<si><t>{v}</t></si>" for v in shared)
    contents.append(f'<?xml version="1.0"?><sst>{body}</sst>')
  buffer = io.BytesIO()
  with zipfile.ZipFile(buffer, "w") as z:
    for name, data in zip(names, contents):
      z.writestr(name, data)
  return buffer.getvalue()


def run_main(setup, expect_excused=False):
  """Runs clause_gate.main() in a temp workspace; returns the parsed JSON.

  `setup` runs inside the temp working directory, so the fixture files land
  where the scan walks.
  """
  workdir = tempfile.mkdtemp()
  old = os.getcwd()
  try:
    os.chdir(workdir)
    if expect_excused:
      NO_REQ.parent.mkdir(parents=True, exist_ok=True)
      NO_REQ.write_text(json.dumps(
          [{"document": "spec.md", "clause": "2.3", "reason": "guidance only"}]
      ), encoding="utf-8")
    elif NO_REQ.exists():
      NO_REQ.unlink()
    setup()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
      clause_gate.main()
    return json.loads(
        out.getvalue().splitlines()[0][len("CLAUSE_RESULT="):]
    )
  finally:
    os.chdir(old)
    shutil.rmtree(workdir, ignore_errors=True)


def script_checks():
  # clauses 1, 2.1, 2.2, 2.3 with only 2.1 registered -> 1, 2.2, 2.3 missing
  def csv_setup():
    write_doc()
    write_register_csv()

  result = run_main(csv_setup)
  check("clauses counted: 4", result["clauses"] == 4)
  check("missing = 3 (1, 2.2, 2.3)", result["missing"] == 3)
  check("register found",
        result["register"] == "./requirements_register.csv")
  check("no uncited docs", result["uncited_docs"] == [])

  # numeric table rows are not read as clauses (covered by the count of 4
  # above: the "1.2 35.6 0.84" table line added no clause)
  check("numeric table row is not a clause", result["clauses"] == 4)

  # citation semantics: 2.2.1 covers 2.2, 12.2 does not
  check("sub-clause 2.2.1 covers 2.2",
        clause_gate.named("2.2", "spec.md | 2.2.1 | load combos"))
  check("12.2 does not cover 2.2",
        not clause_gate.named("2.2", "spec.md | 12.2 | other clause"))

  # xlsx register with shared strings, inside a delivered zip
  def zip_xlsx_setup():
    write_doc()
    data = xlsx_bytes(
        {"A1": 0, "B1": 1, "A2": 2, "B2": 3},
        shared=["document", "clause", "spec.md", "2.3"],
    )
    with zipfile.ZipFile("bundle.zip", "w") as z:
      z.writestr("requirements_register.xlsx", data)

  result = run_main(zip_xlsx_setup)
  check("xlsx shared strings inside zip parsed",
        result["register"].endswith("bundle.zip!requirements_register.xlsx")
        and result["missing"] == 3 and result["rows"] == 1)

  # xlsx register with inline strings
  def inline_xlsx_setup():
    write_doc()
    with open("requirements_register.xlsx", "wb") as h:
      h.write(xlsx_bytes(
          {"A1": "document", "B1": "clause", "A2": "spec.md", "B2": "2.1"}))

  result = run_main(inline_xlsx_setup)
  check("xlsx inline strings parsed",
        result["missing"] == 3 and result["rows"] == 1)

  # an uncited .ifc model appears in uncited_docs
  def ifc_setup():
    csv_setup()
    with open("model.ifc", "w", encoding="utf-8") as h:
      h.write("ISO-10303-21;\nEND-ISO-10303-21;\n")

  result = run_main(ifc_setup)
  check("uncited .ifc listed", result["uncited_docs"] == ["model.ifc"])

  # a no_requirements.json entry covers its clause and is not a register row
  base = run_main(csv_setup)
  result = run_main(csv_setup, expect_excused=True)
  check("no_requirements entry covers its clause",
        result["missing"] == base["missing"] - 1)
  check("excused rows not counted as register rows", result["rows"] == 1)
  if NO_REQ.exists():
    NO_REQ.unlink()


# ---------------------------------------------------------------- harness

REGISTER_TASK = (
    "Deliver a requirements register as a csv."
    " The report `summary.pdf` must be included."
)
SCAN_OUT = """DOCS=1 DEAD=0 UNREAD=0 CANDIDATES_TOTAL=1 DROPPED=0
GOVERNING_DOCS
  docs/criteria.md (2 limit lines)
DO_NOT_CITE"""
LEDGER_OK = json.dumps(
    [{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True}]
)
REPAIR_MARKER = "The requirements register is incomplete"
GAP_FIX_MARKER = "A fresh review of the requirements register found"


def clause_out(missing, clauses=10, rows=4, uncited=(), uncovered=(),
               status=()):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": "./requirements_register.csv", "rows": rows,
      "clauses": clauses, "missing": missing,
      "uncited_docs": list(uncited)}), "UNCOVERED"]
  lines += [f"- {u}" for u in uncovered]
  lines.append("STATUS_STATEMENTS")
  lines += [f"- {s}" for s in status]
  return "\n".join(lines)


FULL = clause_out(0, uncited=[])
MISSING_SEQ = [
    clause_out(8, uncovered=("spec.md | 1 | Scope",)),
    clause_out(4, uncovered=("spec.md | 2.2 | Load",)),
    clause_out(1, uncovered=("spec.md | 1 | Scope",)),
]


class Session:
  """Fake `taskbridge.Session` with canned scan, gate and clause results."""

  def __init__(self, instruction, clause_outputs=(), clause_raises=False):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.clause_outputs = list(clause_outputs)
    self.clause_raises = clause_raises
    self.clause_execs = 0
    self.reg_execs = 0
    self.exec_commands = []
    self.exec_timeouts = []
    self.logs = []

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def exec(self, command, timeout_sec=120):
    self.exec_commands.append(command)
    self.exec_timeouts.append(timeout_sec)
    if "check_ledger.py" in command:
      return {"exit_code": 0, "output": LEDGER_OK}
    if "PLEDOCS" in command:
      return {"exit_code": 0, "output": SCAN_OUT}
    if "PLECLAUSE" in command:
      self.clause_execs += 1
      if self.clause_raises:
        raise RuntimeError("evaluator unreachable")
      output = self.clause_outputs.pop(0) if self.clause_outputs else FULL
      return {"exit_code": 0, "output": output}
    if "PLEREG" in command:
      self.reg_execs += 1
      return {
          "exit_code": 0,
          "output": "REGISTER_ROWS=4\nREGISTER_RESULT=" + json.dumps(
              {"file": "./register.csv", "rows": 4, "uncited": [],
               "dead_cited": 0, "dead_rows": []}),
      }
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    return LEDGER_OK.encode()


class AgentStub:
  """Fake `agent`: canned replies per conversation kind, records calls."""

  def __init__(self, repair_reply="summary", gap_reply="summary"):
    self.repair_reply = repair_reply
    self.gap_reply = gap_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    if any(REPAIR_MARKER in t for t in texts):
      return self.repair_reply
    if any(GAP_FIX_MARKER in t for t in texts):
      return self.gap_reply
    return "summary"

  def repair_calls(self):
    return [c for c in self.calls
            if any(REPAIR_MARKER in str(m.get("content", ""))
                   for m in c)]

  def user_texts(self):
    seen, out = set(), []
    for call in self.calls:
      for message in call:
        if message.get("role") == "user":
          marker = id(message)
          if marker not in seen:
            seen.add(marker)
            out.append(str(message.get("content", "")))
    return out


def run_case(clause_outputs=(), clause_raises=False, **env):
  saved = {key: os.environ.get(key) for key in ("CLAUSES", "MARGIN")}
  os.environ["LEDGER"] = "1"
  os.environ["REGISTER"] = "1"
  os.environ.update({key: str(value) for key, value in env.items()})
  try:
    import harness  # noqa: PLC0415
    importlib.reload(harness)
    stub = AgentStub(**env.pop("_replies", {}))
    harness.agent = stub
    session = Session(
        REGISTER_TASK, clause_outputs=clause_outputs,
        clause_raises=clause_raises)
    summary = asyncio.run(harness.solve(session))
    return harness, session, stub, summary
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def harness_checks():
  # CLAUSES=0 -> the gate never runs
  harness, session, stub, summary = run_case(CLAUSES="0")
  check("CLAUSES=0: no clause exec", session.clause_execs == 0)
  check("CLAUSES=0: no clause log",
        not any(line.startswith("clauses:") for line in session.logs))
  check("CLAUSES=0: summary intact", summary == "summary")

  # M == 0 and no uncited docs -> single scan, no repair round
  harness, session, stub, summary = run_case([FULL])
  check("M=0: exactly one scan", session.clause_execs == 1)
  check("M=0: no repair call", not stub.repair_calls())
  check("M=0: log line", any(
      "clauses: round=1 rows=4 clauses=10 missing=0 docs_uncited=0" in line
      for line in session.logs))

  # still missing after round 1 -> round 2; then 1 <= 20% of 10 stops
  harness, session, stub, summary = run_case(MISSING_SEQ)
  check("missing: at most 2 rounds (3 scans)", session.clause_execs == 3)
  check("missing: two repair calls", len(stub.repair_calls()) == 2)
  check("missing: rounds logged", all(
      any(f"clauses: round={n} " in line for line in session.logs)
      for n in (1, 2, 3)))
  check("scan timeout is 300 s", all(
      t == 300 for c, t in zip(session.exec_commands, session.exec_timeouts)
      if "PLECLAUSE" in c))

  # repair replies never replace the summary
  harness, session, stub, summary = run_case(
      MISSING_SEQ, _replies={"repair_reply": "R" * 300})
  check("repair reply does not replace summary", summary == "summary")

  # 2nd round skipped when the 1st did not reduce the missing count
  harness, session, stub, summary = run_case(
      [clause_out(8), clause_out(8), clause_out(8)])
  check("no reduction: 1 round only", session.clause_execs == 2)
  check("no reduction: one repair call", len(stub.repair_calls()) == 1)

  # 2nd round skipped when M is at most 20% of C
  harness, session, stub, summary = run_case(
      [clause_out(2), clause_out(2), clause_out(2)])
  check("M<=20% of C: 1 round only", session.clause_execs == 2)

  # a crashed scan never crashes the run; the register gate still runs
  harness, session, stub, summary = run_case(clause_raises=True)
  check("scan crash logged", any(
      "clauses: gate failed: RuntimeError" in line for line in session.logs))
  check("scan crash: run continues", summary == "summary")
  check("scan crash: register gate still ran", session.reg_execs >= 1)

  # DESIGN_GAPS -> one fix request to the worker conversation, summary
  # replaced only by a long reply; sent once even across two repair rounds
  repair = "Repaired.\nDESIGN_GAPS:\n- drift ratio exceeds 1.0\n"
  harness, session, stub, summary = run_case(
      MISSING_SEQ,
      _replies={"repair_reply": repair, "gap_reply": "G" * 300})
  check("design_gaps logged once", sum(
      1 for line in session.logs if line.startswith("clauses: design_gaps=1")
  ) == 1)
  gap_texts = [t for t in stub.user_texts() if GAP_FIX_MARKER in t]
  check("one gap fix request naming the gap",
        len(gap_texts) == 1 and "drift ratio exceeds 1.0" in gap_texts[0])
  check("long gap fix reply replaces summary", summary == "G" * 300)

  # DESIGN_GAPS: none -> no fix request
  harness, session, stub, summary = run_case(
      MISSING_SEQ,
      _replies={"repair_reply": "Done.\nDESIGN_GAPS: none\n"})
  check("design_gaps none: no fix request",
        not any(GAP_FIX_MARKER in t for t in stub.user_texts()))
  check("design_gaps none: no log", not any(
      line.startswith("clauses: design_gaps=") for line in session.logs))

  # design_gap_lines handles normal model formatting
  dgl = harness.design_gap_lines
  check("gaps: 'DESIGN_GAPS: none.' is none",
        dgl("DESIGN_GAPS: none.") == [])
  check("gaps: '- none' bullet is none",
        dgl("DESIGN_GAPS:\n- none") == [])
  check("gaps: bold marker keeps the gap",
        dgl("**DESIGN_GAPS:**\n- 10.3: x") == ["- 10.3: x"])
  check("gaps: heading marker keeps the gap",
        dgl("## DESIGN_GAPS:\n1. a") == ["1. a"])
  check("gaps: backticked none", dgl("`DESIGN_GAPS: none`") == [])
  check("gaps: no marker line -> no gaps",
        dgl("All requirements are met.") == [])

  # prompt changes: MARGIN in WORKER_LEDGER and GATE_FIX, register item 5
  check("margin in WORKER_LEDGER", "0.85" in harness.WORKER_LEDGER
        and "unused margin is penalised" in harness.WORKER_LEDGER)
  check("margin in GATE_FIX", "0.85" in harness.GATE_FIX
        and "unused margin is penalised" in harness.GATE_FIX)
  check("register item 5", harness.REGISTER_WORKER.rstrip().endswith(
      "the clause number exactly as printed."))
  _, session_m, _, _ = run_case(MARGIN="0.9")
  check("MARGIN env override", "0.9" in harness.WORKER_LEDGER)


def main():
  script_checks()
  harness_checks()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(f"{'PASS' if ok else 'FAIL'}: {name}")
  print(f"\nclause gate checks: {len(RESULTS) - len(failed)}"
        f"/{len(RESULTS)} passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
