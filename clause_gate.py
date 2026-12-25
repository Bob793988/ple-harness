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
register deliverable, and prints the clauses no register row names. Generic:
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
STATUS = re.compile(r"supersed|cancelled|obsolete|not adopted|for reference only|do not cite", re.I)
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
UNIT = re.compile(r"(degC|degF|m2|m3|mm|cm|km|ft|in|kg|lb|kip|psi|psf|ksf|kN|kPa|MPa|GPa|gpm|gal|hp|kW|MW|kV|sec|min|hr|ton|m)\b", re.I)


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
  """(label, rows): each row is (whole row, its clause cells or whole row)."""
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
    cols, rows = set(), []
    for r in table:
      head = {c for c, v in r if re.match(r"(clause|section|paragraph|reference)\b", v.strip(), re.I) and len(v) < 40}
      if not cols and head:
        cols = head
        continue
      whole = " | ".join(v for _, v in r)
      rows.append((whole, " | ".join(v for c, v in r if c in cols) or whole))
    if rows:
      return label, rows
  return None, []


def main():
  live, status = {}, []
  for r, dirs, files in os.walk("."):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS)
    for n in sorted(files):
      p = os.path.relpath(os.path.join(r, n), ".")
      if n.startswith(".") or DEAD.search(p) or n.lower() in ("task.md", "readme.md", "readme.txt") or "license" in n.lower():
        continue
      if n.lower().endswith(BINARY):
        live[p] = []
        continue
      try:
        body = text(p)
      except Exception:
        continue
      if body is None:
        continue
      status += [(p, " ".join(l.split())[:TEXT]) for l in body.splitlines() if STATUS.search(l)] if len(body) <= LONG_DOC_CHARS else []
      # a long published standard keeps no clause list, but stays live so it
      # can be reported as uncited when no register row cites it
      live[p] = clauses(body) if len(body) <= LONG_DOC_CHARS else []
  label, rows = register()
  try:
    excused = json.load(open("/tmp/ple/no_requirements.json", encoding="utf-8"))
    excused = [json.dumps(e) for e in excused] if isinstance(excused, list) else [json.dumps([k, v]) for k, v in excused.items()]
  except Exception:
    excused = []
  rows += [(e, e) for e in excused]
  total, missing, uncited = 0, [], []
  for p in sorted(live):
    mine = [w for whole, w in rows if cites(p, whole)]
    if not mine:
      uncited.append(p)
    total += len(live[p])
    missing += [(p, c, t[:FULL]) for c, t in live[p] if not any(named(c, w) for w in mine)]
  print("CLAUSE_RESULT=" + json.dumps({
      "register": label, "rows": len(rows) - len(excused), "clauses": total,
      "missing": len(missing), "uncited_docs": uncited}))
  try:  # full clause texts for the batched register decisions (D10-B)
    os.makedirs("/tmp/ple", exist_ok=True)
    with open("/tmp/ple/uncovered.json", "w", encoding="utf-8") as f:
      json.dump([{"document": p, "clause": c, "text": t[:FULL]} for p, c, t in missing], f)
  except OSError:
    pass
  print("UNCOVERED")
  for p, c, t in missing[:CAP]:
    print(f"- {p} | {c} | {t[:TEXT]}")
  print("STATUS_STATEMENTS")
  for p, l in status[:25]:
    print(f"- {p}: {l}")


if __name__ == "__main__":
  main()
