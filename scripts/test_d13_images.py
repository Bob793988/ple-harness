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

"""Regression checks for D13-A: view_image, workbook registers, gate fixes.

1. view_image renders real files: a real PNG sheet (full view, zoomed
   region with verified crop content, oversize JPEG fallback), a real
   two-page PDF (page selection), a corrupt file and a wrong extension
   return error strings without crashing, and /tmp/ple paths are refused
   through the real BlindSession guard,
2. transport: two view_image calls in one turn produce text-only tool
   messages and ONE user image message after all tool messages; the
   minutes-left suffix stays on the last tool message; no base64 in logs,
3. payload cap: images past the budget are dropped oldest-half-first,
4. HTTP 400: images are stripped, the tool is disabled for the session,
   and the request retries once,
5. IMAGES=0 removes the tool,
6. workbook registers: the real mv-conveyance-study artifact (Register
   sheet inside output/submission.zip!conveyance_study.xlsx) yields 5
   rows; a sheet-named register in a plain or zipped xlsx is found and
   read sheet-only; a file named register still wins; the register watch
   never restores an xlsx register (log only),
7. gate fixes: a long document stays live (uncited when no row cites
   it), a governing document with more than 100 limit lines is still
   forced into the citation check, UFC chapter clauses (3-11.2.1) are
   extracted while measurement ranges (1-1.5 m) are not,
8. search errors: evaluate.py errors lead the fix message; the cost
   keywords trigger the search; the audit prompt carries Job 3 and the
   shared script/IFC checks; the image note reaches the role prompts.

Each case fails on main and passes after the fix. Image cases render
real PNG/PDF bytes; the solve-level cases use fake sessions and a
stubbed agent loop.
"""

import asyncio
import copy
import importlib
import io
import json
import os
import pathlib
import re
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
import clause_gate  # noqa: E402, PLC0415

# the D13 features: the suite must fail case by case on a tree without them
D13_READY = hasattr(harness, "view_image")
CG13_READY = hasattr(clause_gate, "register_sheet")

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


TASK = (
    "Deliver the least-cost life-cycle design and a requirements register"
    " as `register.csv`."
)
LEDGER_OK = json.dumps(
    [{"id": "L1", "demand": 1, "limit": 1, "ratio": 1.0, "pass": True}]
)
CANDIDATES = "1. docs/DC-10_mep.md:1: The feeder shall not exceed 400 A.\n"
UNCOVERED = [{"document": "spec.md", "clause": "2.1",
              "text": "The design wind speed shall not exceed 40 m/s."}]


def clause_out(rows, missing, uncovered=(), register="./register.csv",
               sheet=False):
  lines = ["CLAUSE_RESULT=" + json.dumps({
      "register": register, "rows": rows, "clauses": 109,
      "missing": missing, "uncited_docs": [], "suspects": 0,
      "rows_over_limit": False, "row_limit": 0, "sheet": sheet}),
      "UNCOVERED"]
  lines += [f"- {u}" for u in uncovered]
  lines.append("STATUS_STATEMENTS")
  return "\n".join(lines)


def search_result(**kwargs):
  base = {
      "problem": "p1", "goal": "min", "mode": "exhaustive", "complete": True,
      "evaluations": 216, "feasible": True, "x": {"a": 3}, "objective": 1.0,
      "current_feasible": True, "current_objective": 1.0,
      "current_failing": [], "distinct_objectives": 42,
      "rejected_by": {}, "errors": {}, "inert": []}
  base.update(kwargs)
  return "SEARCH_RESULT=" + json.dumps(base)


LIST1 = 'SEARCH_PROBLEMS=["p1"]'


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
  """Fake `taskbridge.Session` with canned runner and clause outputs."""

  def __init__(self, instruction=TASK, clause_outputs=(), uncovered=None,
               register_reads=(), run_outputs=(), governing=None):
    self.instruction = instruction
    self.workdir = "/task"
    self.final_message = ""
    self.clause_outputs = Canned(list(clause_outputs))
    self.uncovered = uncovered
    self.register_reads = Canned(list(register_reads) or ["a,b\n1,2\n"])
    self.run_outputs = Canned(list(run_outputs))
    self.governing = governing or "GOVERNING_DOCS\n- spec.md (5 limit" \
                                 " lines)\nDO_NOT_CITE"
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
      return {"exit_code": 0, "output": self.governing}
    if "PLECLAUSE" in command:
      return {"exit_code": 0, "output": self.clause_outputs.next()}
    if "PLECOPY" in command:
      argv = shlex.split(command.split("<<")[0])
      src, base = argv[-2], argv[-1]
      member = src.partition("!")[2] or src
      return {"exit_code": 0, "output": "REGISTER_COPY=" + base + "."
              + member.rsplit(".", 1)[-1].lower()}
    if "PLEREG" in command:
      return {"exit_code": 0, "output": "REGISTER_ROWS=51\nREGISTER_RESULT="
              + json.dumps({"file": "./register.csv", "rows": 51,
                            "uncited": [], "dead_cited": 0, "dead_rows": []})}
    if "search_runner.py list" in command:
      return {"exit_code": 1, "output": LIST1}
    if "search_runner.py run" in command:
      return {"exit_code": 0, "output": self.run_outputs.next()}
    return {"exit_code": 0, "output": "PKG_MISSING=[]"}

  async def read_file(self, path):
    if path.endswith("uncovered.json"):
      if self.uncovered is None:
        raise RuntimeError("missing file")
      return json.dumps(self.uncovered).encode()
    if path.endswith("candidates.txt"):
      return CANDIDATES.encode()
    if "register" in str(path):
      return self.register_reads.next().encode()
    if path.endswith("ledger.json"):
      return LEDGER_OK.encode()
    if path.endswith("space.json"):
      return json.dumps({"problems": []}).encode()
    raise RuntimeError("missing file")

  async def write_file(self, path, content):
    self.written[path] = content
    return len(content)


class AgentStub:
  """Fake `agent`: replies per conversation kind, records everything."""

  def __init__(self, verifier_reply="PASS"):
    self.verifier_replies = (
        verifier_reply
        if isinstance(verifier_reply, list) else [verifier_reply])
    self.verifier_calls_n = 0
    self.calls = []

  async def __call__(self, session, messages, tools, until, final=False,
                     budget_share=0.7):
    self.calls.append(list(messages))
    texts = [str(m.get("content", "")) for m in messages]
    last_user = texts[-1]
    if "audit whether" in texts[0]:
      reply = self.verifier_replies[
          min(self.verifier_calls_n, len(self.verifier_replies) - 1)]
      self.verifier_calls_n += 1
      return reply
    return "summary"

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

  def texts_with(self, marker):
    return [text for text in self.user_texts() if marker in text]


DEFAULT_ENV = {"LEDGER": "1", "REGISTER": "1", "CLAUSES": "1",
               "SEARCH": "0", "ANCHORS": "1", "MARGIN": "0.85",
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


def make_sheet_png(path, dark_top_left=True):
  """Writes a real 2400x1600 PNG: dark top-left quadrant, light elsewhere."""
  from PIL import Image, ImageDraw

  img = Image.new("RGB", (2400, 1600), (245, 245, 245))
  draw = ImageDraw.Draw(img)
  if dark_top_left:
    draw.rectangle([0, 0, 1199, 799], fill=(10, 10, 10))
  img.save(path, "PNG")
  return pathlib.Path(path).read_bytes()


def make_two_page_pdf(path):
  """Writes a real two-page PDF: white first page, dark second page."""
  from PIL import Image

  white = Image.new("RGB", (1200, 800), (250, 250, 250))
  dark = Image.new("RGB", (1200, 800), (15, 15, 15))
  white.save(path, "PDF", save_all=True, append_images=[dark])
  return pathlib.Path(path).read_bytes()


def run_script(script_text, cwd):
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


def build_xlsx(path, sheets, register_last=False):
  """Builds a real xlsx: `sheets` maps tab name to row lists."""
  worksheets = {}
  rels, tags = [], []
  for i, (name, rows) in enumerate(sheets.items(), start=1):
    body = "".join(
        "<row>"
        + "".join(
            f'<c t="inlineStr"><is><t>{cell}</t></is></c>'
            for cell in row
        )
        + "</row>"
        for row in rows
    )
    xml = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/'
        'spreadsheetml/2006/main"><sheetData>' + body + "</sheetData>"
        "</worksheet>"
    )
    member = f"xl/worksheets/sheet{i}.xml"
    worksheets[member] = xml
    rels.append(
        f'<Relationship Type="http://schemas.openxmlformats.org/'
        f'officeDocument/2006/relationships/worksheet" '
        f'Target="/xl/worksheets/sheet{i}.xml" Id="rId{i}"/>'
    )
  order = list(sheets)
  if register_last:
    order = order[:-1] + [order[-1]]
  for i, name in enumerate(order, start=1):
    tags.append(
        f'<sheet xmlns:r="http://schemas.openxmlformats.org/'
        f'officeDocument/2006/relationships" name="{name}" '
        f'sheetId="{i}" state="visible" r:id="rId{i}"/>'
    )
  overrides = "".join(
      f'<Override PartName="/{member}" ContentType="application/'
      'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
      for member in worksheets
  )
  with zipfile.ZipFile(path, "w") as z:
    z.writestr(
        "[Content_Types].xml",
        '<?xml version="1.0"?><Types xmlns="http://schemas.'
        'openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.'
        'openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + overrides + "</Types>",
    )
    z.writestr(
        "xl/workbook.xml",
        '<workbook xmlns="http://schemas.openxmlformats.org/'
        'spreadsheetml/2006/main"><sheets>' + "".join(tags)
        + "</sheets></workbook>",
    )
    z.writestr(
        "xl/_rels/workbook.xml.rels",
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.'
        'openxmlformats.org/package/2006/relationships">'
        + "".join(rels) + "</Relationships>",
    )
    for member, xml in worksheets.items():
      z.writestr(member, xml)
  return pathlib.Path(path).read_bytes()


REGISTER_SHEET_ROWS = [
    ["document", "clause", "requirement"],
    ["DC-02 Rev2", "2.1", "membrane at least 0.2 mm"],
    ["SDC-02", "1.1", "wind shall not exceed 100 kN"],
    ["DC-02 Rev0", "9.9", "legacy maximum deflection"],
]
DESIGN_SHEET_ROWS = [
    ["item", "value"],
    ["conduit", "50 m"],
]


def case_render():
  """Fix 1: real PNG, PDF, region, JPEG fallback and error paths."""
  if not D13_READY:
    check("1: view_image exists in the harness", False)
    return
  from PIL import Image
  import io as _io

  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13_"))
  try:
    png = make_sheet_png(tmp / "sheet.png")
    mime, encoded, w, h, fw, fh = harness.render_image(png, "sheet.png")
    check("1: full view downscaled to the long-side limit",
          w <= harness.IMAGE_SIDE and h <= harness.IMAGE_SIDE)
    check("1: full view keeps the sheet size and png mime",
          (fw, fh) == (2400, 1600) and mime == "image/png")
    img = Image.open(_io.BytesIO(encoded))
    check("1: the full view decodes at the reported size",
          img.size == (w, h))

    mime, encoded, w, h, fw, fh = harness.render_image(
        png, "sheet.png", region="0,0,0.5,0.5")
    crop = Image.open(_io.BytesIO(encoded)).convert("L")
    mean = sum(crop.getdata()) / (crop.width * crop.height)
    check("1: the zoomed region shows the dark top-left quadrant", mean < 60)
    check("1: the zoomed region keeps full resolution",
          (w, h) == (1200, 800))

    mime, encoded, w, h, fw, fh = harness.render_image(
        png, "sheet.png", region="0.5,0.5,1,1")
    crop = Image.open(_io.BytesIO(encoded)).convert("L")
    mean = sum(crop.getdata()) / (crop.width * crop.height)
    check("1: the bottom-right region is the light half", mean > 200)

    pdf = make_two_page_pdf(tmp / "doc.pdf")
    mime, encoded, w, h, fw, fh = harness.render_image(pdf, "doc.pdf")
    page1 = Image.open(_io.BytesIO(encoded)).convert("L")
    mean1 = sum(page1.getdata()) / (page1.width * page1.height)
    check("1: the pdf default page is page 1", mean1 > 200)
    check("1: the pdf sheet size is reported",
          fw > 0 and fh > 0 and fw == 1200 and fh == 800)
    mime, encoded, w, h, fw, fh = harness.render_image(
        pdf, "doc.pdf", page=2)
    page2 = Image.open(_io.BytesIO(encoded)).convert("L")
    mean2 = sum(page2.getdata()) / (page2.width * page2.height)
    check("1: page 2 shows the dark page", mean2 < 60)
    mime, encoded, w, h, fw, fh = harness.render_image(
        pdf, "doc.pdf", page=2, region="0,0,1,0.5")
    check("1: a pdf region crops the page",
          max(w, h) <= harness.IMAGE_SIDE and w > 0)

    from PIL import Image as PILImage
    noise = PILImage.effect_noise((1100, 850), 64).convert("RGB")
    buf = _io.BytesIO()
    noise.save(buf, "PNG")
    noisy = buf.getvalue()
    mime, encoded, w, h, fw, fh = harness.render_image(noisy, "noise.png")
    check("1: an oversize png is sent as jpeg",
          mime == "image/jpeg" and len(encoded) < harness.IMAGE_JPEG_BYTES)

    wide = PILImage.new("1", (9000, 600), 1)
    for i in range(93):
      for y in range(600):
        wide.putpixel((50 + i * 96, y), 0)
    buf = _io.BytesIO()
    wide.save(buf, "PNG")
    mime, encoded, w, h, fw, fh = harness.render_image(buf.getvalue(),
                                                       "hairline.png")
    thin = Image.open(_io.BytesIO(encoded)).convert("L")
    cols = [min(thin.getpixel((x, y)) for y in range(0, thin.height, 7))
            for x in range(thin.width)]
    groups, prev = 0, False
    for v in cols:
      dark = v < 250
      if dark and not prev:
        groups += 1
      prev = dark
    check("1: hairlines on a wide 1-bit sheet survive the downscale",
          groups >= 85)

    alpha = PILImage.new("RGBA", (800, 600), (0, 0, 0, 0))
    from PIL import ImageDraw as _ID
    adraw = _ID.Draw(alpha)
    adraw.rectangle([0, 290, 799, 310], fill=(0, 0, 0, 255))
    adraw.rectangle([390, 0, 410, 599], fill=(0, 0, 0, 255))
    buf = _io.BytesIO()
    alpha.save(buf, "PNG")
    mime, encoded, w, h, fw, fh = harness.render_image(buf.getvalue(),
                                                       "alpha.png")
    comp = Image.open(_io.BytesIO(encoded)).convert("RGB")
    corner = comp.getpixel((5, 5))
    line = comp.getpixel((400, 100))
    check("1: a transparent png composites on white, not black",
          min(corner) > 240 and max(line) < 80)

    frames = [PILImage.new("RGB", (600, 400), (v, v, v))
              for v in (30, 140, 220)]
    buf = _io.BytesIO()
    frames[0].save(buf, "TIFF", save_all=True,
                   append_images=frames[1:])
    tiff = buf.getvalue()
    mime, encoded, w, h, fw, fh = harness.render_image(tiff, "pages.tiff")
    p1 = Image.open(_io.BytesIO(encoded)).convert("L")
    check("1: a multi-page tiff defaults to page 1",
          abs(sum(p1.getdata()) / (p1.width * p1.height) - 30) < 12)
    mime, encoded, w, h, fw, fh = harness.render_image(
        tiff, "pages.tiff", page=2)
    p2 = Image.open(_io.BytesIO(encoded)).convert("L")
    check("1: a multi-page tiff honours page 2",
          abs(sum(p2.getdata()) / (p2.width * p2.height) - 140) < 12)

    tool_images = []
    session = _ToolSession({"sheet.png": png})
    text = asyncio.run(harness.view_image(
        session, {"path": "corrupt.png"}, tool_images))
    check("2: a corrupt file is an error string, not a crash",
          text.startswith("error:") and not tool_images)
    text = asyncio.run(harness.view_image(
        session, {"path": "notes.txt"}, tool_images))
    check("2: a wrong extension is refused", text.startswith("error:"))
    text = asyncio.run(harness.view_image(
        session, {"path": "sheet.png", "region": "0.5,0.5,0.2,0.2"},
        tool_images))
    check("2: a reversed region is refused", text.startswith("error:"))
    text = asyncio.run(harness.view_image(
        session, {"path": "doc.pdf", "page": 9}, tool_images))
    check("2: an out-of-range page is refused", text.startswith("error:"))
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


class _ToolSession:
  """Fake session holding files in memory, refusing /tmp/ple paths."""

  def __init__(self, files, time_left=None):
    self.files = dict(files)
    self.workdir = "/task"
    self.time_left_value = time_left
    self.logs = []

  def time_left(self):
    return self.time_left_value

  async def log(self, text):
    self.logs.append(text)

  async def read_file(self, path):
    if str(path).startswith("/tmp/ple"):
      raise ValueError(f"forbidden path: {path}")
    if path not in self.files:
      raise FileNotFoundError(path)
    return self.files[path]


def case_guard():
  """Fix 1: the blind guard and the transport-optional call."""
  if not D13_READY:
    check("3: view_image exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13g_"))
  try:
    png = make_sheet_png(tmp / "sheet.png")
    inner = _ToolSession(
        {"sheet.png": png, "output/drawing.png": png})
    blind = harness.BlindSession(inner)
    images = []
    text = asyncio.run(harness.view_image(
        blind, {"path": "/tmp/ple/drawing.png"}, images))
    check("3: a /tmp/ple path is refused by the blind guard",
          text.startswith("error:") and not images)
    check("3: the refusal is counted", blind.refused == 1)
    text = asyncio.run(harness.view_image(
        blind, {"path": "output/drawing.png"}, images))
    check("3: the blind role sees only the task's files",
          text.startswith("error:") and not images and blind.refused == 2)
    text = asyncio.run(harness.view_image(
        inner, {"path": "missing.png"}, None))
    check("3: a missing file is an error without transport",
          text.startswith("error:"))
    images = []
    text = asyncio.run(harness.view_image(
        inner, {"path": "sheet.png", "page": None}, images))
    check("3: a real view queues exactly one image",
          text.startswith("image attached below: sheet.png")
          and len(images) == 1 and "base64" not in text)
    check("3: the queued image carries the sheet size",
          images and images[0]["fw"] == 2400 and images[0]["fh"] == 1600)
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


class ToolReply:
  """A model reply carrying tool calls."""

  def __init__(self, calls):
    self.choices = [types.SimpleNamespace(
        message=types.SimpleNamespace(
            content="looking at the sheets",
            tool_calls=calls,
            model_dump=lambda exclude_none=True: {
                "role": "assistant", "content": "looking at the sheets",
                "tool_calls": calls}),
        finish_reason="tool_calls")]
    self.usage = None


class TextReply:
  """A plain model reply."""

  def __init__(self, text="done"):
    self.choices = [types.SimpleNamespace(
        message=types.SimpleNamespace(
            content=text, tool_calls=None,
            model_dump=lambda exclude_none=True: {
                "role": "assistant", "content": text}),
        finish_reason="stop")]
    self.usage = None


def view_call(call_id, path, **extra):
  args = {"path": path}
  args.update(extra)
  return {
      "id": call_id, "type": "function",
      "function": {"name": "view_image",
                   "arguments": json.dumps(args)},
  }


def client_over(canned):
  completions = types.SimpleNamespace(create=None)

  class Completions:
    async def create(self, **kwargs):
      return canned.pop(0)(kwargs)

  completions = Completions()
  return types.SimpleNamespace(chat=types.SimpleNamespace(
      completions=completions)), completions


def case_transport():
  """Fix 2: text-only tool messages, one image user message, cap, 400."""
  if not D13_READY:
    check("4: the image transport exists in the harness", False)
    return
  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13t_"))
  original_client = harness.client
  original_budget = harness.IMAGE_BUDGET
  try:
    png1 = make_sheet_png(tmp / "one.png", dark_top_left=True)
    png2 = make_sheet_png(tmp / "two.png", dark_top_left=False)
    session = _ToolSession(
        {"one.png": png1, "two.png": png2}, time_left=1000.0)
    snapshots = []

    def first(kwargs):
      snapshots.append(copy.deepcopy(kwargs["messages"]))
      return ToolReply([view_call("c1", "one.png"),
                        view_call("c2", "two.png", region="0,0,0.5,0.5")])

    def second(kwargs):
      snapshots.append(copy.deepcopy(kwargs["messages"]))
      return TextReply("both sheets read")

    canned = [first, second]
    harness.client, completions = client_over(canned)
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "look at the drawings"},
    ]
    text = asyncio.run(harness.agent(
        session, messages, harness.TOOLS, 60))
    check("4: the agent answers after the image turn",
          "both sheets read" in text)
    final = snapshots[-1]
    tool_msgs = [m for m in final if m["role"] == "tool"]
    image_msgs = [m for m in final if m["role"] == "user"
                  and isinstance(m.get("content"), list)]
    check("4: two view_image calls give two tool messages",
          len(tool_msgs) == 2)
    check("4: the tool messages are text only", all(
          isinstance(m["content"], str) for m in tool_msgs))
    check("4: the tool messages name the sheet but carry no bytes", all(
          "image attached below" in m["content"]
          and "base64" not in m["content"] for m in tool_msgs))
    check("4: exactly one user image message follows the tool messages",
          len(image_msgs) == 1
          and final.index(image_msgs[0]) > final.index(tool_msgs[-1]))
    parts = image_msgs[0]["content"]
    check("4: each image has a naming text part before its image_url part",
          len(parts) == 4 and parts[0]["type"] == "text"
          and parts[1]["type"] == "image_url"
          and parts[2]["type"] == "text" and parts[3]["type"] == "image_url"
          and "one.png" in parts[0]["text"]
          and "two.png" in parts[2]["text"])
    check("4: the minutes-left suffix stays on the last tool message",
          "minutes left for this step" in tool_msgs[-1]["content"]
          and all("minutes left" not in str(p.get("text", ""))
                  for p in parts))
    check("4: the logs never hold image bytes", all(
          "base64" not in line and "iVBOR" not in line
          for line in session.logs))

    session2 = _ToolSession(
        {"one.png": png1, "two.png": png2}, time_left=None)
    probe = []
    asyncio.run(harness.view_image(session2, {"path": "one.png"}, probe))
    url1 = len(f"data:{probe[0]['mime']};base64,{probe[0]['b64']}")
    probe = []
    asyncio.run(harness.view_image(session2, {"path": "two.png"}, probe))
    url2 = len(f"data:{probe[0]['mime']};base64,{probe[0]['b64']}")
    # one image fits the budget, two do not
    harness.IMAGE_BUDGET = url1 + url2 - 1
    def first2(kwargs):
      snapshots.append(copy.deepcopy(kwargs["messages"]))
      return ToolReply([view_call("c3", "one.png")])
    def second2(kwargs):
      snapshots.append(copy.deepcopy(kwargs["messages"]))
      return ToolReply([view_call("c4", "two.png")])
    def third2(kwargs):
      snapshots.append(copy.deepcopy(kwargs["messages"]))
      return TextReply("dropped check done")
    harness.client, completions = client_over([first2, second2, third2])
    messages2 = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "look again"},
    ]
    asyncio.run(harness.agent(session2, messages2, harness.TOOLS, 60))
    check("5: the first image request carries only its own image", sum(
        1 for m in snapshots[-2] for p in _parts(m)
        if p.get("type") == "image_url") == 1)
    check("5: the second request carries the first image", any(
        p.get("type") == "image_url"
        for m in snapshots[-2] for p in _parts(m)))
    check("5: over budget the oldest image is dropped for text", any(
        p.get("type") == "text" and p.get("text") == harness.IMAGE_DROP
        for m in snapshots[-1] for p in _parts(m)))
    check("5: the newer image is kept while the oldest is dropped", sum(
        1 for m in snapshots[-1] for p in _parts(m)
        if p.get("type") == "image_url") == 1)
    harness.IMAGE_BUDGET = original_budget

    session3 = _ToolSession({"one.png": png1}, time_left=None)
    def first3(kwargs):
      return ToolReply([view_call("c4", "one.png")])
    def second3(kwargs):
      raise harness.openai.APIError(400)
    def third3(kwargs):
      snapshots.append(kwargs)
      return TextReply("survived the rejection")
    harness.client, completions = client_over([first3, second3, third3])
    messages3 = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "look a third time"},
    ]
    text = asyncio.run(harness.agent(session3, messages3, harness.TOOLS, 60))
    check("6: the run survives an API rejection of images",
          "survived" in text)
    check("6: all images are replaced by text", not any(
        p.get("type") == "image_url"
        for m in messages3 for p in _parts(m)))
    check("6: view_image is disabled for the session",
          getattr(session3, "images_disabled", False) is True)
    check("6: the rejection is logged and retried once", any(
          "images" in line and "rejected" in line
          for line in session3.logs))
    check("6: the retry request has no view_image tool",
          "view_image" not in json.dumps(
              [t["function"]["name"] for t in snapshots[-1]["tools"]]))
  finally:
    harness.client = original_client
    harness.IMAGE_BUDGET = original_budget
    shutil.rmtree(tmp, ignore_errors=True)


def _parts(message):
  content = message.get("content")
  return content if isinstance(content, list) else []


def case_images_off():
  """Fix 5: IMAGES=0 removes the tool from TOOLS and READ_ONLY."""
  code = (
      "import sys, types;"
      "sys.modules['openai']=types.SimpleNamespace("
      "AsyncOpenAI=lambda **k: None);"
      "sys.modules['taskbridge']=types.ModuleType('taskbridge');"
      "import harness;"
      "print(','.join(t['function']['name'] for t in harness.TOOLS));"
      "print(','.join(t['function']['name'] for t in harness.READ_ONLY))"
  )
  env = {**os.environ, "IMAGES": "0", "MODEL_NAME": "test-model"}
  out = subprocess.run(
      [sys.executable, "-c", code], capture_output=True, text=True,
      env=env, cwd=str(ROOT), timeout=120)
  assert out.returncode == 0, out.stderr
  tools, read_only = out.stdout.splitlines()[-2:]
  check("7: IMAGES=0 removes view_image from TOOLS",
        "view_image" not in tools)
  check("7: IMAGES=0 removes view_image from READ_ONLY",
        "view_image" not in read_only)
  check("7: IMAGES=0 keeps the other tools",
        tools == "bash,read_file,write_file")


ARTIFACT_ZIP = (
    ROOT / "artifacts" / "mv-conveyance-study" / "files" / "filesystem"
    / "final_batch4__electrical_task12_conveyance_study__blind"
    / "output" / "submission.zip"
)


def case_register_xlsx():
  """Fix 6: workbook registers, real artifact, watch guard."""
  cg = clause_gate
  if not CG13_READY:
    check("8: the workbook register finder exists", False)
    return

  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13r_"))
  try:
    check("8: the real artifact zip exists", ARTIFACT_ZIP.exists())
    out = tmp / "output"
    out.mkdir()
    shutil.copy(ARTIFACT_ZIP, out / "submission.zip")
    cwd = os.getcwd()
    os.chdir(tmp)
    try:
      label, rows, _ = cg.register()
    finally:
      os.chdir(cwd)
    check("8: the artifact register is found through the sheet name",
          label is not None and label.endswith("conveyance_study.xlsx"))
    check("8: the artifact register sheet yields its 5 rows",
          len(rows) == 5)
    check("8: the register sheet rows carry clause cells", all(
          "UFC" in whole or "PCSFA" in whole for whole, *_ in rows))

    plain = tmp / "plain"
    plain.mkdir()
    (plain / "design.xlsx").write_bytes(build_xlsx(
        plain / "design.xlsx",
        {"Design": DESIGN_SHEET_ROWS, "Register": REGISTER_SHEET_ROWS}))
    cwd = os.getcwd()
    os.chdir(plain)
    try:
      label, rows, _ = cg.register()
    finally:
      os.chdir(cwd)
    check("8: a sheet-named register is found in a plain xlsx",
          label == str(plain / "design.xlsx") or label.endswith("design.xlsx"))
    check("8: only the register sheet is read",
          len(rows) == 3 and any("SDC-02" in whole for whole, *_ in rows)
          and not any("conduit" in whole for whole, *_ in rows))

    zipped = tmp / "zipped"
    zipped.mkdir()
    xlsx = build_xlsx(zipped / "design.xlsx",
                      {"Design": DESIGN_SHEET_ROWS,
                       "Register": REGISTER_SHEET_ROWS})
    with zipfile.ZipFile(zipped / "output.zip", "w") as z:
      z.writestr("design.xlsx", xlsx)
    cwd = os.getcwd()
    os.chdir(zipped)
    try:
      label, rows, _ = cg.register()
    finally:
      os.chdir(cwd)
    check("8: a sheet-named register is found inside a zip",
          label is not None and label.endswith("output.zip!design.xlsx")
          and len(rows) == 3)

    winner = tmp / "winner"
    winner.mkdir()
    (winner / "register.csv").write_text(
        "document,clause\nDC-02,2.1\n", encoding="utf-8")
    (winner / "design.xlsx").write_bytes(build_xlsx(
        winner / "design.xlsx",
        {"Register": REGISTER_SHEET_ROWS}))
    cwd = os.getcwd()
    os.chdir(winner)
    try:
      label, rows, _ = cg.register()
    finally:
      os.chdir(cwd)
    check("8: a file named register still wins", label.endswith(
        "register.csv") and len(rows) == 1)

    scan_tree = tmp / "scan"
    (scan_tree / "output").mkdir(parents=True)
    (scan_tree / "docs").mkdir()
    (scan_tree / "docs" / "DC-02_spec.md").write_text(
        "The membrane shall be at least 0.2 mm thick.\n", encoding="utf-8")
    xlsx = build_xlsx(tmp / "design.xlsx",
                      {"Design": DESIGN_SHEET_ROWS,
                       "Register": REGISTER_SHEET_ROWS})
    with zipfile.ZipFile(scan_tree / "output" / "submission.zip", "w") as z:
      z.writestr("design.xlsx", xlsx)
    script = (
        harness.REGISTER_SCAN
        .replace("__GOVERNING__", json.dumps(["docs/DC-02_spec.md"]))
        .replace("__DEAD__", json.dumps([]))
        .replace("__ALL_LIVE__", json.dumps(["docs/DC-02_spec.md"]))
    )
    out = run_script(script, scan_tree)
    rows_m = re.search(r"REGISTER_ROWS=(\d+)", out)
    result = json.loads(out[out.rfind("REGISTER_RESULT=")
                            + len("REGISTER_RESULT="):])
    check("8: the harness scan reads the workbook register",
          rows_m and int(rows_m.group(1)) == 3)
    check("8: the workbook register cites the governing document",
          result["file"].endswith("submission.zip!design.xlsx")
          and result["uncited"] == [])
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_watch_xlsx():
  """Fix 6 + R2: a pure register file is restored, a workbook sheet is not."""
  if not D13_READY:
    check("9: the workbook register guard exists in the harness", False)
    return
  session = Session(
      clause_outputs=[
          clause_out(51, 3, ["spec.md | 2.1 | wind speed"],
                     register="./register.xlsx"),
          clause_out(51, 0, register="./register.xlsx"),
          clause_out(20, 2, register="./register.xlsx"),
          clause_out(51, 0, register="./register.xlsx"),
      ],
      uncovered=UNCOVERED)
  stub = AgentStub(verifier_reply=[
      "FAIL: register.xlsx rows are wrong", "PASS"])
  run_case(session, stub)
  check("9: a shrunken pure xlsx register is restored", any(
      "clauses: restored" in line for line in session.logs))
  check("9: the restore message reaches the worker", any(
      "The register lost rows in the last round" in text
      for text in stub.user_texts()))

  session = Session(
      clause_outputs=[
          clause_out(51, 3, ["spec.md | 2.1 | wind speed"],
                     register="output/submission.zip!book.xlsx",
                     sheet=True),
          clause_out(51, 0, register="output/submission.zip!book.xlsx",
                     sheet=True),
          clause_out(20, 2, register="output/submission.zip!book.xlsx",
                     sheet=True),
          clause_out(51, 0, register="output/submission.zip!book.xlsx",
                     sheet=True),
      ],
      uncovered=UNCOVERED)
  stub = AgentStub(verifier_reply=[
      "FAIL: register rows are wrong", "PASS"])
  run_case(session, stub)
  check("9: a shrunken workbook-sheet register is logged, not restored",
        any("no restore" in line and "sheet" in line
            for line in session.logs))
  check("9: no restore conversation runs for a workbook sheet", not any(
      "clauses: restored" in line for line in session.logs))
  check("9: no restore message reaches the worker", not any(
      "The register lost rows in the last round" in text
      for text in stub.user_texts()))


def case_gate_fixes():
  """Fix 7: long docs stay live, >100-hit docs forced, UFC clauses."""
  cg = clause_gate
  if not CG13_READY:
    check("10: the clause-gate changes exist", False)
    return

  tmp = pathlib.Path(tempfile.mkdtemp(prefix="ple_d13c_"))
  try:
    filler = "General scope text without numbers.\n" * 4000
    (tmp / "big.md").write_text(
        filler + "10.1 The reactor pressure shall not exceed 120 degC.\n",
        encoding="utf-8")
    (tmp / "small.md").write_text(
        "2.1 The membrane shall be at least 0.2 mm thick.\n",
        encoding="utf-8")
    cwd = os.getcwd()
    os.chdir(tmp)
    try:
      live_backup = cg.main
      import contextlib
      buf = io.StringIO()
      with contextlib.redirect_stdout(buf):
        cg.main()
    finally:
      os.chdir(cwd)
    out = buf.getvalue()
    result = json.loads(out[out.find("CLAUSE_RESULT=")
                            + len("CLAUSE_RESULT="):].splitlines()[0])
    check("10: a long document stays live in the clause scan",
          "big.md" in result["uncited_docs"])
    check("10: a long document contributes no clause rows",
          result["register"] is None and "missing" in result)

    lines = cg.clauses(
        "1-1 Purpose and scope of these criteria.\n"
        "1-1.1 General requirements apply to every structure.\n"
        "1-1.2 Marking and labeling requirements apply.\n"
        "1-1.5 m of clear width shall be maintained.\n"
        "1-1.3 Access requirements apply to each room.\n"
        "1-1.3.1 Primary circuits shall be concrete-encased duct banks.\n"
        "1-1.3.2 Spares shall be provided at each pull box.\n")
    labels = [c[0] for c in lines]
    check("10: UFC chapter clauses are extracted",
          "1-1.1" in labels and "1-1.3.1" in labels and "1-1.3.2" in labels)
    check("10: a measurement range is not a clause", all(
        "1-1.5" != label for label in labels) and len(labels) == 4)
    check("10: a chapter clause is matched in register rows",
          cg.named("3-11.2.1", "UFC 3-550-01 | 3-11.2.1 | duct banks"))

    session = Session(
        governing="GOVERNING_DOCS\n- docs/DC-10_mep.md (150 limit lines)\n"
                  "- spec.md (5 limit lines)\nDO_NOT_CITE",
        clause_outputs=[clause_out(51, 0)],
        uncovered=UNCOVERED)
    stub = AgentStub()
    run_case(session, stub)
    plereg = [c for c in session.exec_commands if "PLEREG" in c]
    check("10: a governing document with 150 limit lines is forced",
          plereg and "docs/DC-10_mep.md" in plereg[0])
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def case_search_and_prompts():
  """Fix 8: search errors lead the message; cost keywords; prompts."""
  if not D13_READY:
    check("12: the shared audit checks exist in the harness", False)
    check("11: the search errors lead the fix message", False)
    return
  session = Session(
      instruction="Deliver the design as `design.pdf`.",
      run_outputs=[search_result(
          feasible=False, rejected_by={"r1": 9},
          errors={"KeyError: 'x9'": 12, "ZeroDivisionError: float": 3})])
  stub = AgentStub()
  run_case(session, stub, SEARCH="1", ANCHORS="0", CLAUSES="0",
           REGISTER="0")
  fixes = [text for text in stub.user_texts()
           if "found gaps the deliverables must close" in text]
  errors_texts = [text for text in fixes
                  if "evaluate.py raised these errors" in text]
  check("11: the search errors lead the fix message", bool(errors_texts))
  check("11: the top errors are listed with counts", any(
      "KeyError: 'x9' x12" in text and "ZeroDivisionError: float x3" in text
      for text in errors_texts))
  check("11: the errors come before any limit hint", any(
      text.find("evaluate.py raised these errors")
      < text.find("No feasible point found") for text in errors_texts))

  for phrase in ("cost-effective design", "the cheapest option",
                 "lower total cost", "minimum total cost",
                 "total project cost"):
    check(f"11: the search triggers on '{phrase}'",
          bool(harness.SEARCH_KEYWORD.search(phrase)))
  check("11: unrelated phrases do not trigger the search",
        not harness.SEARCH_KEYWORD.search("as short as possible"))

  check("12: the audit prompt carries the shared script check",
        harness.SCRIPT_CHECK in harness.VERIFIER
        and harness.SCRIPT_CHECK in harness.VERIFIER_AUDIT)
  check("12: the audit prompt carries the shared IFC check",
        harness.IFC_CHECK in harness.VERIFIER
        and harness.IFC_CHECK in harness.VERIFIER_AUDIT)
  check("12: the audit prompt adds the consistency job", all(
      word in harness.VERIFIER_AUDIT for word in
      ("derated", "diversity", "mating parts", "balances")))
  check("12: the view_image note reaches the role prompts", all(
      "view_image" in prompt for prompt in
      (harness.PLANNER, harness.WORKER, harness.VERIFIER_AUDIT)))
  check("12: the tool description tells the model to zoom first",
        "whole sheet first" in harness.VIEW_IMAGE["function"]["description"]
        and "zoom" in harness.VIEW_IMAGE["function"]["description"])


def main():
  case_render()
  case_guard()
  case_transport()
  case_images_off()
  case_register_xlsx()
  case_watch_xlsx()
  case_gate_fixes()
  case_search_and_prompts()
  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS" if ok else "FAIL") + f": {name}")
  total, passed = len(RESULTS), len(RESULTS) - len(failed)
  print(f"\nD13 images checks: {passed}/{total} passed")
  return 0 if not failed else 1


if __name__ == "__main__":
  sys.exit(main())
