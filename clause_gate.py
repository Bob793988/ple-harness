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

"""Clause coverage of the register deliverable (D9-B).

Runs inside the task container, standard library only. Lists the numbered
clauses, notes and tables of every live task document, finds the newest
register deliverable, and prints the clauses no register row names, plus
suspect register rows a grader would count as wrong (D13-A7). Generic:
no task ids, no grader access; it sees only what the agent sees.
"""

import csv
import html
import io
import json
import os
import re
import subprocess
import sys
import zipfile

SKIP_DIRS = ("output", "templates")
DEAD = re.compile(r"supersed|cancel|void|obsolete|archive", re.I)
STATUS = re.compile(
    r"supersed|cancelled|obsolete|not adopted|for reference only"
    r"|do[ _-]not[ _-]cite", re.I)
# more clauses than this is a published standard: consulted, not enumerated
LONG_DOC_CHARS = 60000
BINARY = (".ifc", ".rvt", ".ply", ".las", ".laz", ".e57", ".step", ".stp")
CAP, TEXT, FULL = 150, 170, 900

NUM = re.compile(
    r"^(?:(section|sec\.?|clause|paragraph|para\.?|note|item|§)\s*)?"
    r"((?:[A-Z]\.)?(?:\d{1,2}-)?\d{1,2}(?:\.\d{1,2}){0,3})\s*[.):]?\s+"
    r"(?:[-\u2013\u2014]\s*)?(\S.*)$", re.I)
NAMED = re.compile(
    r"^(table|figure|appendix|response|requirement)\s+"
    r"([A-Z]?-?\d{1,2}(?:[-.]\d{1,2})?|[A-Z])(?![A-Za-z0-9])[ .:\-\u2013\u2014]*(.*)$", re.I)
# a dash-form number followed by a unit ("1-1.5 m") is a measurement, not
# a clause; longer units first so "mm" is not read as "m"
UNIT = re.compile(r"(degC|degF|m2|m3|mm|cm|km|ft|in|kg|lb|kip|psi|psf|ksf|kN|kPa|MPa|GPa|gpm|gal|hp|kW|MW|kV|sec|min|hr|ton|m)\b")

# --- register hygiene (D13-A7): suspect rows, deterministic, no model call
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12}
# a document-code-like token: "ASCE 7-22", "UFC 3-301-01", "SDC-02", "P-2192"
DOCREF = re.compile(
    r"(?<![\w.])(?:[A-Z]{2,}[-\s][\w.\-]*\d[\w.\-]*|[A-Z]-\d[\w.\-]*)")
CLAUSETOK = re.compile(
    r"(?<![\w.])((?:table|figure|appendix|sheet|section|sec\.?|clause|note"
    r"|part|chapter)\s*)?(\d{1,2}(?:\.\d{1,2}){0,3}-\d{1,3}(?:\.\d{1,2}){0,2}"
    r"|\d{1,2}-\d{1,3}(?:\.\d{1,2}){0,2}"
    r"|\d{1,2}(?:\.\d{1,2}){1,3}|\d{1,2})(?![\w.])", re.I)
NUMTOK = re.compile(
    r"(?<![\w.])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?|-?\.\d+)(?!\d)")
NUMWORD = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", re.I)
UNIT_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*"
    r"(degC|degF|m2|m3|mm|cm|km|ft|in|kg|lb|kip|psi|psf|ksf|kN|kPa|MPa|GPa"
    r"|gpm|gal|hp|kW|MW|kV|ton|m)\b", re.I)
UNIT_DIM = {"mm": "L", "cm": "L", "m": "L", "km": "L", "ft": "L", "in": "L",
            "kg": "M", "lb": "M", "psi": "P", "psf": "P", "ksf": "P",
            "kPa": "P", "MPa": "P", "GPa": "P", "kW": "W", "MW": "W",
            "hp": "W", "kip": "F"}
UNIT_VAL = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "ft": 0.3048,
            "in": 0.0254, "kg": 1.0, "lb": 0.45359237, "kip": 453.59237,
            "psi": 6894.757, "psf": 47.88026, "ksf": 47880.26,
            "kPa": 1000.0, "MPa": 1e6, "GPa": 1e9, "kW": 1000.0,
            "MW": 1e6, "hp": 745.6999}


def strip(x):
  return html.unescape(re.sub(r"<[^>]+>", " ", x))


def sheet_rows(z, only=None):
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
      for ref, attrs, body in re.findall(r'<c\b(?:\s+r="([A-Z]+)\d+")?([^>]*[^/>])?>(.*?)</c>', row, re.S):
        v = " ".join(strip(body).split())
        if 't="s"' in attrs and v.isdigit() and int(v) < len(shared):
          v = " ".join(shared[int(v)].split())
        if v:
          cells.append((ref, v))
      if cells:
        out.append(cells)
  return out


def text(p):
  low = p.lower()
  if low.endswith((".md", ".txt")):
    return open(p, encoding="utf-8", errors="replace").read(400000)
  if low.endswith(".pdf"):
    r = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=90)
    return r.stdout.decode("utf-8", "replace")
  if low.endswith(".docx"):
    x = zipfile.ZipFile(p).read("word/document.xml").decode("utf-8", "replace")
    # one line per table row, one line per paragraph
    x = re.sub(r"<w:tr\b.*?</w:tr>", lambda m: re.sub(r"</w:p>", " ", m.group(0).replace("</w:tc>", " | ")), x, flags=re.S)
    return "\n".join(strip(a) for a in re.split(r"</w:p>|</w:tr>", x))
  if low.endswith(".xlsx"):
    return "\n".join(" | ".join(v for _, v in r) for r in sheet_rows(zipfile.ZipFile(p)))
  if low.endswith(".dxf"):
    rows = open(p, encoding="utf-8", errors="replace").read(3000000).splitlines()
    return "\n".join(rows[i + 1] for i in range(len(rows) - 1) if rows[i].strip() in ("1", "3"))
  return None


def key(num):
  out = []
  for x in num.split("."):
    if x.isdigit():
      out.append(int(x))
    elif re.match(r"^\d{1,2}-\d{1,3}$", x):
      # a chapter-prefixed clause number, e.g. UFC's 3-11.2.1
      a, b = x.split("-")
      out += [int(a), int(b)]
    else:
      out.append(ord(x[0]) + 100)
  return out


def follows(prev, cur):
  # a heading number continues the numbering, so table cells do not pass
  if prev is None:
    return cur[0] <= 2 and all(c <= 1 for c in cur[1:])
  if len(cur) > len(prev):
    return cur[:len(prev)] == prev and all(c <= 2 for c in cur[len(prev):])
  head, last = cur[:-1], cur[-1]
  return prev[:len(head)] == head and 0 < last - prev[len(head)] <= 3


def clauses(body):
  out, seen, prev, notes = [], set(), None, None
  for raw in body.splitlines():
    line = " ".join(raw.split())
    if not line or re.search(r"\.{5,}", line):
      continue
    m, n, label, title = NUM.match(line), NAMED.match(line), None, line
    if n and (not n.group(3) or n.group(3)[0].isupper() or n.group(3)[0] in "(|"):
      label = n.group(1).title() + " " + n.group(2)
    elif m and re.search(r"[A-Za-z]{2,}", m.group(3)) and re.match(r"[A-Za-z(\"'\u201c]", m.group(3)):
      word, num, title = m.groups()
      # a chapter-prefixed number is a clause unless a unit follows
      # ("1-1.5 m of clear width" is a measurement, not a clause)
      chapter = "-" not in num or not UNIT.match(title)
      k = key(num)
      if (word or "").lower() in ("note", "item"):
        if chapter and follows(notes, k):
          notes, label = k, "Note " + num
      elif chapter and follows(prev, k):
        prev, label = k, num
    if label and label not in seen:
      seen.add(label)
      out.append([label, title])
    elif out and len(out[-1][1]) < FULL:
      out[-1][1] += " " + line
  # a bare parent title is not a clause of its own
  return [c for c in out if not (len(c[1]) < 60 and any(o[0].startswith(c[0] + ".") for o in out))]


def code(p):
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
  if not tokens:
    return None
  return re.compile(r"(?<![A-Za-z0-9])" + r"[^A-Za-z0-9]*".join(re.escape(t) for t in tokens) + r"(?![0-9])", re.I)


def cites(p, row):
  stem = [t for t in re.split(r"[^A-Za-z0-9]+", os.path.splitext(os.path.basename(p))[0]) if t]
  return any(f and f.search(row) for f in (finder(code(p)), finder(stem)))


def named(label, where):
  num = label.split()[-1]
  if label[0].isdigit() or re.match(r"[A-Z]\.\d", label):
    # the clause itself or one of its sub-clauses
    return bool(re.search(r"(?<![0-9.\-])" + re.escape(num) + r"(?![0-9])", where, re.I))
  return bool(re.search(label[:3] + r"[a-z]*\.?\s*" + re.escape(num) + r"(?![0-9A-Za-z])", where, re.I))


def word_num(word):
  n = WORD_NUM.get(word.lower())
  if n is not None:
    return n
  try:
    return int(word)
  except ValueError:
    return None


def parse_limits(task_text):
  """Register limits: defaults, each replaced by what the task text states.

  Args:
    task_text: The task brief text, or "" when unavailable.

  Returns:
    A dict with keys "doc" (documents per row), "clause" (clauses per row),
    "number" (numbers per row), "row" (rows judged) and "value" (whether
    the value column is scored, so a contradiction is suspect).
  """
  # a limit exists only when the task states it: briefs differ, and some
  # accept rows that cite two documents
  limits = {"doc": None, "clause": None, "number": None, "row": None,
            "value": True}
  t = " ".join((task_text or "").split())
  words = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
  cap = r"(?:at most|no more than|more than|up to|maximum of)\s+"
  if re.search(r"one document per row|more than one document", t, re.I):
    limits["doc"] = 1
  for name, noun in (("clause", "clauses?"), ("number", "numbers?")):
    m = re.search(cap + words + r"\s+" + noun, t, re.I)
    if m and word_num(m.group(1)):
      limits[name] = word_num(m.group(1))
  m = re.search(r"(?:at most|first)\s+(\d+)\s+(?:register\s+)?rows", t, re.I)
  if m:
    limits["row"] = int(m.group(1))
  if re.search(r"value[^.\n]{0,80}not[^.\n]{0,30}scored", t, re.I):
    limits["value"] = False
  return limits


def number(value):
  try:
    return float(str(value).replace(",", ""))
  except ValueError:
    return None


def numbers_in(text):
  out = []
  for m in NUMTOK.finditer(text or ""):
    v = number(m.group(1))
    if v is not None:
      out.append(v)
  out += [float(WORD_NUM[w.lower()]) for w in NUMWORD.findall(text or "")]
  return out


def unit_pairs(text):
  out = []
  for m in UNIT_RE.finditer(text or ""):
    v = number(m.group(1))
    if v is not None:
      out.append((v, m.group(2).lower()))
  return out


def converts(value, unit, pairs):
  """Whether value in unit matches a clause number in a convertible unit."""
  u = (unit or "").lower()
  dim = UNIT_DIM.get(u)
  if dim is None or value is None:
    return False
  base = value * UNIT_VAL.get(u, 1.0)
  for n, u2 in pairs:
    if UNIT_DIM.get(u2) == dim and u2 in UNIT_VAL:
      other = n * UNIT_VAL[u2]
      if abs(base - other) <= 0.005 * max(abs(base), abs(other)):
        return True
  return False


def clause_occurs(num, name, body):
  if name and re.search(
      re.escape(name.strip()) + r"\s*" + re.escape(num), body, re.I
  ):
    return True
  return bool(re.search(r"(?<![0-9.])" + re.escape(num) + r"(?![0-9])", body))


def clause_text_of(clauses_list, toks, body):
  """The cited clause's text, or a window around the number in the body."""
  for _, num in toks:
    for label, text in clauses_list or []:
      if label.split()[-1] == num:
        return text
  for _, num in toks:
    m = re.search(r"(?<![0-9.])" + re.escape(num) + r"(?![0-9])", body or "")
    if m:
      return (body or "")[m.start():m.start() + 900]
  return ""


def hygiene(live, bodies, rows, limits, label=None):
  """Suspect register rows with reasons (D13-A7).

  Args:
    live: doc path -> clause list (empty for long or binary documents).
    bodies: doc path -> extracted text, or None for binaries.
    rows: register rows as (whole, clause cells, doc, value, units) strings.
    limits: task-stated limits from `parse_limits`.
    label: path of the register deliverable, excluded from the corpus so
      a top-level text register cannot vouch for its own citations.

  Returns:
    A list of "reason | row excerpt" strings, counted in full and printed
    capped. Documents are counted against the live workspace corpus, so a
    citation that matches no workspace document falls to the not-in-workspace
    check instead of the multi-document one.
  """
  out = []
  reg = os.path.normpath(label) if label else None
  corpus = "\n".join(
      b for p2, b in bodies.items()
      if b and (reg is None or os.path.normpath(p2) != reg))
  for whole, cl, doc, value, units in rows:
    reasons = []
    # only the document cell names the authority; other cells mention
    # buildings, models and studies without citing them
    cited = sorted(p for p in live if cites(p, doc or whole))
    # "EOR-NDDC-A2-S01" also matches a file coded "NDDC-A2": one citation
    codes = {p: "-".join(code(p)).lower() for p in cited}
    cited = [p for p in cited if not any(
        codes[p] and codes[p] != codes[q] and codes[p] in codes[q]
        for q in cited)]
    refs = doc or ""
    docrefs = []
    for m in DOCREF.finditer(refs):
      if m.group(0) not in docrefs:
        docrefs.append(m.group(0))
    toks = [(m.group(1), m.group(2)) for m in CLAUSETOK.finditer(cl)]
    if limits["doc"] and len(cited) > limits["doc"]:
      reasons.append(
          f"cites {len(cited)} documents (limit {limits['doc']})")
    if limits["clause"] and len(toks) > limits["clause"]:
      reasons.append(
          f"cites {len(toks)} clauses (limit {limits['clause']})")
    if limits["number"] and len(numbers_in(value)) > limits["number"]:
      reasons.append(
          f"carries {len(numbers_in(value))} numbers (limit"
          f" {limits['number']})")
    if live and not cited:
      for tok in docrefs:
        if tok not in corpus:
          reasons.append(f"cites {tok}, which no workspace document is or names")
    primary = cited[0] if cited else None
    body = bodies.get(primary) if primary else None
    if primary and body and toks and not any(
        clause_occurs(num, name, body) for name, num in toks
    ):
      reasons.append(
          "cited clause " + ", ".join(num for _, num in toks)
          + f" does not occur in {primary}")
    if primary and limits["value"] and body:
      values = numbers_in(re.sub(r"\([^)]*\)", " ", value))
      text = clause_text_of(live.get(primary), toks, body)
      cnums = numbers_in(text)
      cpairs = unit_pairs(text)
      if values and cnums:
        covered = any(
            abs(v - n) <= 0.005 * max(abs(v), abs(n))
            for v in values for n in cnums
        ) or any(converts(v, u, cpairs) for v, u in unit_pairs(
            value + " " + units))
        if not covered:
          reasons.append(
              "value " + " ".join(value.split())[:40]
              + " is not stated by the cited clause")
    for reason in reasons:
      out.append(reason + " | " + " ".join(whole.split())[:160])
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
    if not name or not rid or not re.search(r"register|compliance matrix", name.group(1), re.I):
      continue
    target = rel.get(rid.group(1), "").lstrip("/")
    if not target.startswith("xl/"):
      target = "xl/" + target
    return target
  return None


def register():
  """(label, rows, heads): each row is (whole row, clause cells, doc, value,
  units) strings; heads maps the detected value/units/doc column refs."""
  found = []
  for root, dirs, files in os.walk("."):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() != "templates")
    for n in sorted(files):
      p = os.path.join(root, n)
      ok = lambda x: "register" in os.path.basename(x).lower() and x.lower().endswith((".csv", ".xlsx"))
      try:
        if ok(n):
          found.append((0, os.path.getmtime(p), p, open(p, "rb").read(), None))
        elif n.lower().endswith(".zip"):
          with zipfile.ZipFile(p) as z:
            found += [(1, os.path.getmtime(p), p + "!" + m, z.read(m), None) for m in z.namelist() if ok(m)]
            for m in z.namelist():
              if ok(m) or not m.lower().endswith(".xlsx"):
                continue
              try:
                sheet = register_sheet(zipfile.ZipFile(io.BytesIO(z.read(m))))
              except Exception:
                continue
              if sheet:
                found.append((-1, os.path.getmtime(p), p + "!" + m, z.read(m), sheet))
        elif n.lower().endswith(".xlsx"):
          with zipfile.ZipFile(p) as z:
            sheet = register_sheet(z)
          if sheet:
            found.append((-2, os.path.getmtime(p), p, open(p, "rb").read(), sheet))
      except Exception:
        continue
  for _, _, label, data, sheet in sorted(found, key=lambda f: f[:3], reverse=True):
    try:
      if label.lower().endswith(".csv"):
        table = [[(str(i), v) for i, v in enumerate(r) if v] for r in csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))]
      else:
        table = sheet_rows(zipfile.ZipFile(io.BytesIO(data)), only=sheet)
    except Exception:
      continue
    cols, rows, heads = set(), [], {}
    for r in table:
      head = {c for c, v in r if re.match(r"(clause|section|paragraph|reference)\b", v.strip(), re.I) and len(v) < 40}
      if not cols and head:
        cols = head
        for c, v in r:
          s = v.strip().lower()
          if "doc" not in heads and re.match(r"(document|doc|source)\b", s) and len(v) < 60:
            heads["doc"] = c
          elif "value" not in heads and re.match(r"value\b", s) and len(v) < 40:
            heads["value"] = c
          elif "units" not in heads and re.match(r"units?\b", s) and len(v) < 40:
            heads["units"] = c
        continue
      whole = " | ".join(v for _, v in r)
      pick = lambda ref: " | ".join(v for c, v in r if c == ref) if ref else ""
      rows.append((
          whole,
          " | ".join(v for c, v in r if c in cols) or whole,
          pick(heads.get("doc")),
          pick(heads.get("value")),
          pick(heads.get("units")),
      ))
    if rows:
      heads["sheet"] = sheet is not None
      return label, rows, heads
  return None, [], {}


def main():
  live, bodies, status = {}, {}, []
  for r, dirs, files in os.walk("."):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS)
    for n in sorted(files):
      p = os.path.relpath(os.path.join(r, n), ".")
      if n.startswith(".") or DEAD.search(p) or n.lower() in ("task.md", "readme.md", "readme.txt") or "license" in n.lower():
        continue
      if n.lower().endswith(BINARY):
        live[p] = []
        bodies[p] = None
        continue
      try:
        body = text(p)
      except Exception:
        continue
      if body is None:
        continue
      bodies[p] = body
      status += [(p, " ".join(l.split())[:TEXT]) for l in body.splitlines() if STATUS.search(l)] if len(body) <= LONG_DOC_CHARS else []
      # a long published standard keeps no clause list, but stays live so it
      # can be reported as uncited when no register row cites it
      live[p] = clauses(body) if len(body) <= LONG_DOC_CHARS else []
  label, rows, heads = register()
  # the harness replaces the quoted placeholder by a JSON string literal
  task_text = "__TASK_TEXT__"
  if not task_text or task_text.startswith("__TASK"):
    try:
      task_text = open("task.md", encoding="utf-8", errors="replace").read(200000)
    except OSError:
      task_text = ""
  limits = parse_limits(task_text)
  suspects = hygiene(live, bodies, rows, limits, label)
  over = bool(limits["row"]) and len(rows) > limits["row"]
  try:
    excused = json.load(open("/tmp/ple/no_requirements.json", encoding="utf-8"))
    excused = [json.dumps(e) for e in excused] if isinstance(excused, list) else [json.dumps([k, v]) for k, v in excused.items()]
  except Exception:
    excused = []
  rows += [(e, e, "", "", "") for e in excused]
  total, missing, uncited = 0, [], []
  for p in sorted(live):
    mine = [r[1] for r in rows if cites(p, r[0])]
    if not mine:
      uncited.append(p)
    total += len(live[p])
    missing += [(p, c, t[:FULL]) for c, t in live[p] if not any(named(c, w) for w in mine)]
  print("CLAUSE_RESULT=" + json.dumps({
      "register": label, "rows": len(rows) - len(excused), "clauses": total,
      "missing": len(missing), "uncited_docs": uncited,
      "suspects": len(suspects), "rows_over_limit": over,
      "row_limit": limits["row"] or 0,
      "sheet": bool(heads.get("sheet"))}))
  try:  # full clause texts for the batched register decisions (D10-B)
    os.makedirs("/tmp/ple", exist_ok=True)
    with open("/tmp/ple/uncovered.json", "w", encoding="utf-8") as f:
      json.dump([{"document": p, "clause": c, "text": t[:FULL]} for p, c, t in missing], f)
  except OSError:
    pass
  print("UNCOVERED")
  for p, c, t in missing[:CAP]:
    print(f"- {p} | {c} | {t[:TEXT]}")
  print("REGISTER_SUSPECTS")
  for s in suspects[:CAP]:
    print("- " + s)
  print("STATUS_STATEMENTS")
  for p, l in status[:25]:
    print(f"- {p}: {l}")


if __name__ == "__main__":
  main()
