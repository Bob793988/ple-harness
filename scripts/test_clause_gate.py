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
import shlex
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
DECIDER_MARKER = "Clauses to decide"
MERGE_MARKER = "must cover every requirement below"
GAP_FIX_MARKER = "A fresh review of the requirements register found"
REGISTER_CSV = (
    "document,clause,requirement\n"
    "spec.md,2.1,design wind speed\n"
    "spec.md,2.2,load combination\n"
)
UNCOVERED = [
    {"document": "spec.md", "clause": "2.1",
     "text": "The design wind speed shall not exceed 40 m/s."},
    {"document": "spec.md", "clause": "2.2",
     "text": "Loads shall be combined with a factor of 1,200 kN per table."},
]


def clause_out(missing, clauses=10, rows=4, uncited=(), uncovered=(),
               status=()):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": "./register.csv", "rows": rows,
      "clauses": clauses, "missing": missing,
      "uncited_docs": list(uncited)}), "UNCOVERED"]
  lines += [f"- {u}" for u in uncovered]
  lines.append("STATUS_STATEMENTS")
  lines += [f"- {s}" for s in status]
  return "\n".join(lines)


FULL = clause_out(0, uncited=[])
MISSING = clause_out(2, uncovered=("spec.md | 2.1 | wind",))


def decider_rows(entries):
  return json.dumps(entries)


ALL_ROW = decider_rows([
    {"n": 1, "verdict": "row", "requirement": "wind speed",
     "value": "40", "units": "m/s", "items": "tower"},
    {"n": 2, "verdict": "row", "requirement": "load factor",
     "value": "1200", "units": "kN", "items": "tower"},
])
ALL_NONE = decider_rows([
    {"n": 1, "verdict": "none", "reason": "scope statement"},
    {"n": 2, "verdict": "none", "reason": "background"},
])


class Session:
  """Fake `taskbridge.Session` with canned scan and /tmp/ple files."""

  def __init__(self, instruction, clause_outputs=(), clause_raises=False,
               uncovered=UNCOVERED, no_requirements=None):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.clause_outputs = list(clause_outputs)
    self.clause_raises = clause_raises
    self.uncovered = uncovered
    self.no_requirements = no_requirements
    self.clause_execs = 0
    self.reg_execs = 0
    self.exec_commands = []
    self.exec_timeouts = []
    self.written = {}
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
    if "PLECOPY" in command:
      argv = shlex.split(command.split("<<")[0])
      src, base = argv[-2], argv[-1]
      member = src.partition("!")[2] or src
      return {"exit_code": 0, "output": "REGISTER_COPY=" + base + "."
              + member.rsplit(".", 1)[-1].lower()}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("uncovered.json"):
      return json.dumps(self.uncovered).encode()
    if path.endswith("no_requirements.json"):
      if self.no_requirements is None:
        raise RuntimeError("missing file")
      return json.dumps(self.no_requirements).encode()
    if path.endswith("register.csv"):
      return REGISTER_CSV.encode()
    if "register_example" in path:
      return REGISTER_CSV.encode()
    if path.endswith("ledger.json"):
      return LEDGER_OK.encode()
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class AgentStub:
  """Fake `agent`: canned replies per conversation kind, records calls."""

  def __init__(self, decider_reply=ALL_ROW, merge_reply="summary",
               gap_reply="summary", other_reply="summary"):
    self.decider_reply = decider_reply
    self.merge_reply = merge_reply
    self.gap_reply = gap_reply
    self.other_reply = other_reply
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False, budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    if any(DECIDER_MARKER in t for t in texts):
      return self.decider_reply
    if any(GAP_FIX_MARKER in t for t in texts):
      return self.gap_reply
    if any(MERGE_MARKER in t for t in texts):
      return self.merge_reply
    return self.other_reply

  def decider_calls(self):
    return [c for c in self.calls
            if any(DECIDER_MARKER in str(m.get("content", ""))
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


def run_case(clause_outputs=(), clause_raises=False, tokens=None,
             uncovered=None, **env):
  saved = {key: os.environ.get(key) for key in ("CLAUSES", "MARGIN")}
  os.environ["LEDGER"] = "1"
  os.environ["REGISTER"] = "1"
  os.environ.update({key: str(value) for key, value in env.items()})
  try:
    import harness  # noqa: PLC0415
    importlib.reload(harness)
    stub = AgentStub(**env.pop("_stub", {}))
    harness.agent = stub
    session = Session(
        REGISTER_TASK, clause_outputs=clause_outputs,
        clause_raises=clause_raises,
        **({} if uncovered is None else {"uncovered": uncovered}))
    if tokens is not None:
      session.token_used = tokens
    summary = asyncio.run(harness.solve(session))
    return harness, session, stub, summary
  finally:
    for key, value in saved.items():
      if value is None:
        os.environ.pop(key, None)
      else:
        os.environ[key] = value


def harness_checks():
  # M == 0 and no uncited docs -> single scan, no decision loop
  harness, session, stub, summary = run_case([FULL])
  check("M=0: exactly one scan", session.clause_execs == 1)
  check("M=0: no decider call", not stub.decider_calls())
  check("M=0: log line", any(
      "clauses: round=1 rows=4 clauses=10 missing=0 docs_uncited=0"
      " decided=0 none=0 needs_check=0" in line for line in session.logs))
  check("M=0: summary intact", summary == "summary")

  # missing clauses -> one decision loop, accepted rows, merge conversation,
  # one re-scan; no second decision round
  harness, session, stub, summary = run_case([MISSING, FULL])
  check("loop: two scans by the gate (watch re-scans come later)",
      session.clause_execs >= 2 and session.clause_execs % 2 == 1)
  check("loop: one decider conversation per batch",
      len(stub.decider_calls()) == 1)
  check("loop: accepted rows written", json.loads(
      session.written["/tmp/ple/register_rows.json"]) == [
          {"document": "spec.md", "clause": "2.1",
           "requirement": "wind speed", "value": "40", "units": "m/s",
           "items": "tower"},
          {"document": "spec.md", "clause": "2.2",
           "requirement": "load factor", "value": "1200", "units": "kN",
           "items": "tower"}])
  check("loop: merge conversation ran", any(
      MERGE_MARKER in t for t in stub.user_texts()))
  check("loop: re-scan log", any(
      "clauses: round=2 rows=4 clauses=10 missing=0 docs_uncited=0"
      " decided=2 none=0 needs_check=0" in line for line in session.logs))
  check("loop: format example from the register", any(
      "document,clause,requirement" in str(m.get("content", ""))
      for call in stub.decider_calls() for m in call))
  check("loop: scan timeout 300", all(
      t == 300 for c, t in zip(session.exec_commands, session.exec_timeouts)
      if "PLECLAUSE" in c))

  # a "none" for every clause leaves the register untouched: no merge
  # conversation, no register_rows.json, none verdicts in no_requirements
  harness, session, stub, summary = run_case(
      [MISSING, FULL], _stub={"decider_reply": ALL_NONE})
  check("all none: no merge conversation",
      not any(MERGE_MARKER in t for t in stub.user_texts()))
  check("all none: register_rows not written",
      "/tmp/ple/register_rows.json" not in session.written)
  no_req = json.loads(session.written["/tmp/ple/no_requirements.json"])
  check("all none: no_requirements entries",
      no_req == [{"document": "spec.md", "clause": "2.1",
                  "reason": "scope statement"},
                 {"document": "spec.md", "clause": "2.2",
                  "reason": "background"}])
  check("all none: re-scan log", any(
      "decided=0 none=2 needs_check=0" in line for line in session.logs))

  # missing n re-asked once, only for the missing ones; still missing ->
  # needs_check
  partial = decider_rows([
      {"n": 1, "verdict": "row", "requirement": "wind speed",
       "value": "40", "units": "m/s", "items": "tower"}])
  harness, session, stub, summary = run_case(
      [MISSING, FULL], _stub={"decider_reply": partial})
  calls = stub.decider_calls()
  check("re-ask: two decider conversations", len(calls) == 2)
  second = str(calls[1][-1].get("content", ""))
  check("re-ask: only the missing clause", "2.2" in second
        and "| 2.1 |" not in second)
  check("re-ask: answered clause accepted", any(
      "decided=1 none=0 needs_check=1" in line for line in session.logs))

  # a value number the clause does not print goes to needs_check, never to
  # the register: "0.5" is not in "0.55"; "1200" matches "1,200"
  zero55 = [{"document": "spec.md", "clause": "2.1",
             "text": "The design wind speed shall not exceed 40 m/s."},
            {"document": "spec.md", "clause": "2.2",
             "text": "The deflection limit is 0.55 of the span."}]
  bad_value = decider_rows([
      {"n": 1, "verdict": "none", "reason": "scope"},
      {"n": 2, "verdict": "row", "requirement": "limit",
       "value": "0.5", "units": "-", "items": "x"}])
  harness, session, stub, summary = run_case(
      [MISSING, FULL], uncovered=zero55,
      _stub={"decider_reply": bad_value})
  check("numbers: 0.5 vs 0.55 -> needs_check", any(
      "decided=0 none=1 needs_check=1" in line for line in session.logs))
  check("numbers: 0.5 case writes no register rows",
      "/tmp/ple/register_rows.json" not in session.written)
  harness, session, stub, summary = run_case(
      [MISSING, FULL],
      _stub={"decider_reply": decider_rows([
          {"n": 1, "verdict": "row", "requirement": "wind",
           "value": "40", "units": "m/s", "items": "x"},
          {"n": 2, "verdict": "row", "requirement": "load",
           "value": "1,200", "units": "kN", "items": "x"}])})
  rows = json.loads(session.written["/tmp/ple/register_rows.json"])
  check("numbers: 1,200 accepted verbatim",
      rows[1]["value"] == "1,200" and rows[1]["clause"] == "2.2")

  # the merge reply never replaces the summary, even a long one
  harness, session, stub, summary = run_case(
      [MISSING, FULL], _stub={"merge_reply": "M" * 300})
  check("merge reply does not replace summary", summary == "summary")

  # DESIGN_GAPS from the merge -> one gap fix request to work, summary
  # replaced only by a long reply
  merge_gaps = "Rows merged.\nDESIGN_GAPS:\n- drift ratio exceeds 1.0\n"
  harness, session, stub, summary = run_case(
      [MISSING, FULL],
      _stub={"merge_reply": merge_gaps, "gap_reply": "G" * 300})
  check("design_gaps logged once", sum(
      1 for line in session.logs
      if line.startswith("clauses: design_gaps=1")) == 1)
  gap_texts = [t for t in stub.user_texts() if GAP_FIX_MARKER in t]
  check("one gap fix naming the gap",
      len(gap_texts) == 1 and "drift ratio exceeds 1.0" in gap_texts[0])
  check("long gap fix reply replaces summary", summary == "G" * 300)

  # a crashed scan never crashes the run; the register gate still runs
  harness, session, stub, summary = run_case(clause_raises=True)
  check("scan crash logged", any(
      "clauses: gate failed: RuntimeError" in line for line in session.logs))
  check("scan crash: run continues", summary == "summary")
  check("scan crash: register gate still ran", session.reg_execs >= 1)

  # CLAUSES=0 -> the gate never runs
  harness, session, stub, summary = run_case(CLAUSES="0")
  check("CLAUSES=0: no clause exec", session.clause_execs == 0)
  check("CLAUSES=0: no clause log",
      not any(line.startswith("clauses:") for line in session.logs))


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
