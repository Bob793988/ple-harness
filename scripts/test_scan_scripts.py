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

"""Script-level checks for the D8.1 DOC_SCAN and REGISTER_SCAN constants.

Runs the two embedded scripts for real (as subprocesses in a fixture tree):

1. an inline-string xlsx register (no sharedStrings.xml) is read row by row,
2. an invented document whose name shares only a revision and a year with
   register rows stays uncited,
3. a register row citing a live Rev2 document is not flagged when the dead
   list holds Rev0 of the same code, while a Rev0-citing row is.

Fixture names are generic (DC/SDC/ZZ codes), never real task documents.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import types
import zipfile

os.environ.setdefault("MODEL_NAME", "test-model")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


class _FakeClient:
  def __init__(self, **kwargs):
    pass


sys.modules.setdefault(
    "openai", types.SimpleNamespace(AsyncOpenAI=_FakeClient)
)

import harness  # noqa: E402, PLC0415

XLSX_SHEET = """<?xml version="1.0"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheetData>
<row r="1"><c r="A1" t="inlineStr"><is><t>id</t></is></c><c r="B1" t="inlineStr"><is><t>document</t></is></c><c r="C1" t="inlineStr"><is><t>requirement</t></is></c></row>
<row r="2"><c r="A2" t="inlineStr"><is><t>1</t></is></c><c r="B2" t="inlineStr"><is><t>DC-02 Rev2</t></is></c><c r="C2" t="inlineStr"><is><t>membrane at least 0.2 mm</t></is></c></row>
<row r="3"><c r="A3" t="inlineStr"><is><t>2</t></is></c><c r="B3" t="inlineStr"><is><t>SDC-02</t></is></c><c r="C3" t="inlineStr"><is><t>wind shall not exceed 100 kN</t></is></c></row>
<row r="4"><c r="A4" t="inlineStr"><is><t>3</t></is></c><c r="B4" t="inlineStr"><is><t>annual report Rev2 2026</t></is></c><c r="C4" t="inlineStr"><is><t>cover page required</t></is></c></row>
<row r="5"><c r="A5" t="inlineStr"><is><t>4</t></is></c><c r="B5" t="inlineStr"><is><t>DC-02 Rev0</t></is></c><c r="C5" t="inlineStr"><is><t>legacy maximum deflection clause</t></is></c></row>
</sheetData>
</worksheet>
"""


def make_xlsx(path):
  with zipfile.ZipFile(path, "w") as z:
    z.writestr(
        "[Content_Types].xml",
        '<?xml version="1.0"?><Types'
        ' xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType='
        '"application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
        'worksheet+xml"/></Types>',
    )
    z.writestr("xl/worksheets/sheet1.xml", XLSX_SHEET)


def run(script_text, cwd):
  handle = tempfile.NamedTemporaryFile(
      "w", suffix=".py", delete=False, encoding="utf-8"
  )
  handle.write(script_text)
  handle.close()
  result = subprocess.run(
      [sys.executable, handle.name],
      capture_output=True,
      text=True,
      cwd=cwd,
      timeout=120,
  )
  os.unlink(handle.name)
  assert result.returncode == 0, result.stderr
  return result.stdout


def build_tree(root):
  docs = root / "docs"
  docs.mkdir()
  (docs / "DC-02_Mechanical_Rev2.md").write_text(
      "The membrane shall be at least 0.2 mm thick.\n"
      "Pressure must not exceed 10 bar.\n"
  )
  (docs / "SDC-02_seismic_criteria.md").write_text(
      "Wind shall not exceed 100 kN.\n"
      "Drift must stay below h/400.\n"
  )
  (docs / "ZZ-99_Unknown_Memo_Rev2_2026.md").write_text(
      "The annex shall include a cover page.\n"
  )
  (docs / "DC-02_Mechanical_Rev0_superseded.md").write_text(
      "The old membrane shall be at least 0.1 mm thick.\n"
  )
  (root / "templates").mkdir()
  (root / "templates" / "tpl.md").write_text(
      "Template shall be ignored.\n"
  )


def main():
  tmp = pathlib.Path(tempfile.mkdtemp())
  try:
    source = tmp / "source"
    source.mkdir()
    build_tree(source)

    out = run(harness.DOC_SCAN, source)
    header = out.splitlines()[0]
    assert "DEAD=1" in header and "UNREAD=0" in header, header
    governing = {}
    section = None
    for line in out.splitlines():
      if line.strip() == "GOVERNING_DOCS":
        section = "g"
        continue
      if line.strip() == "DO_NOT_CITE":
        section = "d"
        continue
      hit = re.match(r"(.+?) \((\d+) limit lines", line.strip())
      if section == "g" and hit:
        governing[hit.group(1)] = int(hit.group(2))
    assert (
        governing["docs/DC-02_Mechanical_Rev2.md"] == 2
        and governing["docs/SDC-02_seismic_criteria.md"] == 2
        and governing["docs/ZZ-99_Unknown_Memo_Rev2_2026.md"] == 1
    ), governing
    candidates = (source / "..").resolve()
    assert not list(source.glob("candidates.txt")), (
        "candidates.txt must land in /tmp/ple, not the workdir")

    # the register appears only after the sweep, as in a real run
    delivery = source / "deliverables"
    delivery.mkdir()
    make_xlsx(delivery / "S22_requirements_register.xlsx")

    all_live = sorted(governing)
    forced = [p for p in all_live if 1 <= governing[p] <= 100]
    script = (
        harness.REGISTER_SCAN.replace("__GOVERNING__", json.dumps(forced))
        .replace("__DEAD__", json.dumps(["docs/DC-02_Mechanical_Rev0_superseded.md"]))
        .replace("__ALL_LIVE__", json.dumps(all_live))
    )
    result = json.loads(
        run(script, source).split("REGISTER_RESULT=", 1)[1].strip()
    )

    assert result["rows"] == 4, result
    assert "docs/ZZ-99_Unknown_Memo_Rev2_2026.md" in result["uncited"], (
        "a document sharing only Rev2/2026 with rows must stay uncited")
    assert (
        "docs/DC-02_Mechanical_Rev2.md" not in result["uncited"]
        and "docs/SDC-02_seismic_criteria.md" not in result["uncited"]
    ), result
    assert result["dead_cited"] == 1, result
    assert any("Rev0" in row and "legacy" in row
               for row in result["dead_rows"]), result
    assert not any("Rev2" in row for row in result["dead_rows"]), (
        "a live-Rev2 citation must not be flagged against the dead Rev0")
    assert result["file"].endswith("S22_requirements_register.xlsx"), result

    print("scan-script checks: 3/3 passed")
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
  main()
