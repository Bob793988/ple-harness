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

"""D15/T1: turn a task's container snapshots into gradable artifacts folders.

During a run a sidecar on the VM saves each task container's deliverables every
10 minutes:

    ~/snaps/<container name>/<DD_HHMM>.tgz   paths inside are absolute container
                                             paths without the leading slash
    ~/snaps/index.txt      lines: HH:MM <container name> <line count of
                                             flex_traffic.log at that time>
    ~/flex_traffic.log     one line per model call, UTC:
                                             DD HH:MM:SS model tier prompt cached output

For one task this script builds one entry folder per snapshot, laid out exactly
as `eval/run.py --artifacts` of the PLE kit accepts it (see the kit's
docs/artifacts.md; the finished run's own export in artifacts/ is the
template): a copy of submission.yaml plus an artifacts/ folder holding
.gitattributes, .gitignore, a manifest.json with git blob ids, and
<task-id>/files/<container path> for every file in the snapshot.

    python3 scripts/grade_snapshots.py --task <task-id>
    python3 scripts/grade_snapshots.py --task <task-id> --run --csv out.csv

For every snapshot folder the grading command is printed; nothing is graded
unless --run is given. --run grades code-graded tasks only (`grading: checks`
in the kit's eval/dev_set.yaml) and never tasks that need a judge (rubric,
checks-judge). Snapshots holding no deliverable file are listed as such and
get no folder. --csv collects the graded scores into one CSV with the columns
task, snapshot, minutes_since_start, cumulative_calls, prompt_tokens,
cached_tokens, output_tokens, cost_usd, p, hard_gate, objective, score.

Minutes since start counts from the first line of flex_traffic.log (or
--start "DD HH:MM"); cumulative calls is the index.txt line count of
flex_traffic.log at the snapshot, so it is the shared log's global count —
three tasks share that log. The task's own tokens and cost come from its
trajectory (final_metrics) or --trajectory, never from the shared log; the
cost uses the PAID price table of scripts/run_report.py and prints "-" for
models outside the table. Any value that is absent prints "-": never a guess.

The script is read-only against the snapshots and the kit; it writes only
under --out. It never runs a judge and never prints file contents.
"""

import argparse
import csv
import datetime
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import collect_results  # noqa: E402  (scripts/ is on sys.path when run directly)
import run_report  # noqa: E402

# The kit's own .gitattributes and .gitignore in an artifacts folder
# (kit/artifacts.py ATTRIBUTES_TEXT / IGNORE_TEXT, kit/export.py _layout).
ATTRIBUTES_TEXT = (
    "# written by the kit: git keeps these files byte for byte (no line-ending"
    " conversion, no filter such as Git LFS, no $Id$ expansion, no"
    " re-encoding)\n* -text -filter -ident -working-tree-encoding\n"
)
IGNORE_TEXT = (
    "# written by the kit: git commits every file here, whatever a .gitignore"
    " above leaves out\n!*\n"
)
# Snapshot file name: <DD_HHMM>.tgz (or .tar.gz).
SNAP_RE = re.compile(r"^(\d{2})_(\d{2})(\d{2})\.(tgz|tar\.gz)$")
# flex_traffic.log line: DD HH:MM:SS <model...tier...> prompt cached output.
TRAFFIC_RE = re.compile(
    r"^(\d{2}) (\d{2}):(\d{2}):(\d{2}) (.+?) (\d+) (\d+) (\d+)\s*$"
)
# index.txt line: HH:MM <container name> <line count>.
INDEX_RE = re.compile(r"^(\d{2}):(\d{2}) (\S+) (\d+)\s*$")
# eval/dev_set.yaml: "- id: <task>" entries and their "grading:" line.
DEV_ID_RE = re.compile(r"^- id:\s*(\S+)\s*$")
DEV_GRADING_RE = re.compile(r"^\s+grading:\s*(\S+)\s*$")
# Junk and git metadata the kit's exporter skips (kit/artifacts.py junk and
# bundle_excluded, kit/export.py task_folder).
JUNK_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX"})
GIT_NAMES = frozenset({".gitignore", ".gitattributes", ".gitmodules"})
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
CSV_COLUMNS = [
    "task", "snapshot", "minutes_since_start", "cumulative_calls",
    "prompt_tokens", "cached_tokens", "output_tokens", "cost_usd",
    "p", "hard_gate", "objective", "score",
]


def git_blob_id(data):
  """Returns the git blob id of `data` (sha1 of "blob <len>\\0<data>").

  Args:
    data: The file content as bytes.

  Returns:
    The hexadecimal blob id, matching `git hash-object`.
  """
  return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def excluded(rel):
  """Returns whether a snapshot path is skipped like the kit's exporter skips.

  Args:
    rel: The container path without the leading slash.

  Returns:
    True for git metadata, OS metadata and anything with an unsafe path.
  """
  parts = rel.split("/")
  if rel.startswith("/") or ".." in parts or "\\" in rel or CONTROL_RE.search(rel):
    return True
  if ".git" in parts or any(p in GIT_NAMES for p in parts):
    return True
  return any(p in JUNK_NAMES or p.startswith("._") for p in parts)


def read_snapshot(path):
  """Reads a snapshot tarball into {container path: content}.

  Args:
    path: Path to the <DD_HHMM>.tgz file.

  Returns:
    A dict mapping each regular file's container path (no leading slash) to
    its bytes; unsafe or excluded paths are skipped and named in the returned
    list's companion `skipped`. Symlinks and other non-regular members are
    ignored, as the kit's capture holds no links.
  """
  files, skipped = {}, []
  with tarfile.open(path, "r:gz") as tar:
    for member in tar:
      rel = member.name
      # The sidecar writes container paths without a leading slash; a leading
      # slash, a traversal, git metadata or a non-regular member (a symlink
      # especially) is skipped and reported, never followed.
      if not member.isfile() or excluded(rel):
        skipped.append(rel)
        continue
      handle = tar.extractfile(member)
      if handle is None:
        skipped.append(rel)
        continue
      files[rel] = handle.read()
  return files, skipped


def parse_snapshot_name(name):
  """Parses a snapshot file name into (day, minute-of-day), or None.

  Args:
    name: The file name, e.g. "26_0930.tgz".

  Returns:
    (day, hh * 60 + mm) or None when the name does not match <DD_HHMM>.tgz.
  """
  match = SNAP_RE.match(name)
  if not match:
    return None
  day, hh, mm = (int(match.group(i)) for i in (1, 2, 3))
  if hh > 23 or mm > 59:
    return None
  return day, hh * 60 + mm


def load_index(path):
  """Reads index.txt into {(hhmm, container): line count}.

  Args:
    path: Path to index.txt, or None when absent.

  Returns:
    A dict keyed by (HH:MM, container name); unreadable lines are skipped.
  """
  out = {}
  if path is None or not path.is_file():
    return out
  for line in path.read_text(errors="replace").splitlines():
    match = INDEX_RE.match(line.strip())
    if match:
      out[(match.group(1) + match.group(2), match.group(3))] = int(
          match.group(4))
  return out


def load_traffic(path):
  """Reads flex_traffic.log into a list of call dicts.

  Args:
    path: Path to flex_traffic.log, or None when absent.

  Returns:
    A list of {day, minute, model, prompt, cached, output} dicts in file
    order; lines that do not match the documented format are skipped.
  """
  calls = []
  if path is None or not path.is_file():
    return calls
  for line in path.read_text(errors="replace").splitlines():
    match = TRAFFIC_RE.match(line.strip())
    if not match:
      continue
    calls.append({
        "day": int(match.group(1)),
        "minute": int(match.group(2)) * 60 + int(match.group(3)),
        "model": match.group(5),
        "prompt": int(match.group(6)),
        "cached": int(match.group(7)),
        "output": int(match.group(8)),
    })
  return calls


def find_container(snaps, task, container=None):
  """Finds the snapshot container folder for one task.

  Args:
    snaps: The snapshot root directory.
    task: The task id.
    container: Explicit container folder name, or None to match by task id.

  Returns:
    The container folder name.

  Raises:
    SystemExit: When no folder or several folders match the task id.
  """
  if container:
    if not (snaps / container).is_dir():
      sys.exit(f"no container folder {snaps / container}")
    return container
  if not snaps.is_dir():
    sys.exit(f"no snapshot root {snaps}")
  matches = [
      d.name for d in sorted(snaps.iterdir()) if d.is_dir()
      and (d.name == task or d.name.startswith(task + "__") or task in d.name)
  ]
  if len(matches) != 1:
    sys.exit(
        f"expected one container folder for {task} under {snaps}, found"
        f" {matches or 'none'}; pass --container"
    )
  return matches[0]


def load_dev_set(kit):
  """Reads the kit's eval/dev_set.yaml task ids and grading modes.

  Args:
    kit: Path to the PLE kit checkout.

  Returns:
    {task id: grading mode} ("checks", "rubric" or "checks-judge"); tasks
    without a grading line map to "".
  """
  path = kit / "eval" / "dev_set.yaml"
  out = {}
  if not path.is_file():
    return out
  current = None
  for line in path.read_text(errors="replace").splitlines():
    match = DEV_ID_RE.match(line)
    if match:
      current = match.group(1)
      out[current] = ""
      continue
    match = DEV_GRADING_RE.match(line)
    if match and current is not None:
      out[current] = match.group(1)
  return out


def submission_model(entry):
  """Reads the model_api line of the entry's submission.yaml, or "".

  Args:
    entry: The harness entry directory.

  Returns:
    The model_api value, or "" when unavailable.
  """
  path = entry / "submission.yaml"
  if not path.is_file():
    return ""
  for line in path.read_text(errors="replace").splitlines():
    if line.startswith("model_api:"):
      return line.split(":", 1)[1].strip()
  return ""


def task_tokens(entry, task, trajectory=None):
  """Reads one task's own token totals from its trajectory final_metrics.

  Args:
    entry: The harness entry directory (default trajectory location
      artifacts/<task>/trajectory.json).
    task: The task id.
    trajectory: Explicit trajectory.json path, or None for the default.

  Returns:
    {prompt, cached, output} token counts, or None when unavailable. The
    shared flex_traffic.log is never used here.
  """
  path = trajectory or (entry / "artifacts" / task / "trajectory.json")
  if not path.is_file():
    return None
  try:
    data = json.loads(path.read_text(errors="replace"))
  except (OSError, ValueError):
    return None
  metrics = data.get("final_metrics") if isinstance(data, dict) else None
  if not isinstance(metrics, dict):
    return None
  out = {}
  for key, name in (("prompt", "total_prompt_tokens"),
                    ("cached", "total_cached_tokens"),
                    ("output", "total_completion_tokens")):
    value = metrics.get(name)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
      return None
    out[key] = int(value)
  return out


def build_folder(folder, task, files, entry, final_message=None,
                 dev_set=""):
  """Writes one snapshot as an entry folder the kit's --artifacts accepts.

  Args:
    folder: The entry folder to write (created fresh).
    task: The task id.
    files: {container path: content} from the snapshot.
    entry: The harness entry to copy submission.yaml and the manifest
      template (dev_set digest, harness name) from.
    final_message: Optional final message text to write as final_message.md.
    dev_set: Dev-set digest override; defaults to the entry's manifest.

  Returns:
    The manifest dict that was written.
  """
  # Rebuild only the kit layout; a previous grading run's run/ directory and
  # any other content of the folder are preserved for CSV collection.
  if (folder / "artifacts").exists():
    shutil.rmtree(folder / "artifacts")
  (folder / "submission.yaml").unlink(missing_ok=True)
  (folder / "artifacts" / task / "files").mkdir(parents=True)
  shutil.copyfile(entry / "submission.yaml", folder / "submission.yaml")
  root = folder / "artifacts"
  (root / ".gitattributes").write_text(ATTRIBUTES_TEXT, encoding="utf-8")
  (root / ".gitignore").write_text(IGNORE_TEXT, encoding="utf-8")
  manifest = {"format": 1, "created": "", "tasks": {}}
  old = entry / "artifacts" / "manifest.json"
  if old.is_file():
    try:
      previous = json.loads(old.read_text(errors="replace"))
      if isinstance(previous, dict):
        manifest["dev_set"] = previous.get("dev_set", "")
        harness = previous.get("harness") or {}
        if isinstance(harness, dict):
          manifest["harness"] = {
              k: harness.get(k) for k in ("name", "model_api")
              if harness.get(k)
          }
    except (OSError, ValueError):
      pass
  if dev_set:
    manifest["dev_set"] = dev_set
  blobs = {}
  for rel in sorted(files):
    target = root / task / "files" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(files[rel])
    blobs[rel] = git_blob_id(files[rel])
  message = (final_message or "").encode("utf-8")
  (root / task / "final_message.md").write_bytes(message)
  manifest["tasks"][task] = {
      "files": blobs,
      "final_message": git_blob_id(message),
      "deleted": [],
      "skipped": [],
  }
  manifest["created"] = datetime.datetime.now(
      datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
  (root / "manifest.json").write_text(
      json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
  return manifest


def grading_command(folder, kit, run_dir):
  """Returns the shell command that grades one snapshot folder.

  Args:
    folder: The snapshot entry folder.
    kit: Path to the PLE kit checkout.
    run_dir: Where the grading run's results.json is written.

  Returns:
    The command string, to be run from the kit directory.
  """
  return (
      f"cd {kit} && uv run python eval/run.py --artifacts {folder}"
      f" --out {run_dir}"
  )


def collect_row(task, snap, minutes, calls, tokens, cost, metrics, score):
  """Builds one CSV row dict, "-" for every missing value.

  Args:
    task: The task id. snap: The snapshot name. minutes: Minutes since start
      or None. calls: Cumulative calls or None. tokens: {prompt, cached,
      output} or None. cost: Cost in USD or None. metrics: verifier metrics
      dict or {}. score: The graded score or None.

  Returns:
    A dict keyed by CSV_COLUMNS.
  """
  def num(value, digits=None):
    if value is None:
      return "-"
    if digits is not None:
      return f"{value:.{digits}f}"
    return str(value)

  row = {
      "task": task,
      "snapshot": snap,
      "minutes_since_start": num(minutes, 1),
      "cumulative_calls": num(calls),
      "prompt_tokens": num(tokens["prompt"] if tokens else None),
      "cached_tokens": num(tokens["cached"] if tokens else None),
      "output_tokens": num(tokens["output"] if tokens else None),
      "cost_usd": num(cost, 4),
      "p": num(collect_results.metric(metrics, collect_results.METRIC_KEYS["p"]),
               3),
      "hard_gate": num(collect_results.metric(
          metrics, collect_results.METRIC_KEYS["hard_gate"]), 3),
      "objective": num(collect_results.metric(
          metrics, collect_results.METRIC_KEYS["objective"]), 3),
      "score": num(score, 3),
  }
  return row


def write_csv(path, rows):
  """Writes CSV rows with the header CSV_COLUMNS.

  Args:
    path: The CSV file to write.
    rows: A list of row dicts from collect_row.
  """
  with open(path, "w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for row in rows:
      writer.writerow(row)


def main(argv=None):
  """Command-line entry point; returns the process exit status."""
  repo = HERE.parent
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument("--task", required=True, help="the task id")
  parser.add_argument("--snaps", default="~/snaps", help="snapshot root")
  parser.add_argument("--traffic", default="~/flex_traffic.log",
                      help="the shared flex_traffic.log")
  parser.add_argument("--index", default=None, help="index.txt (default:"
                      " <snaps>/index.txt)")
  parser.add_argument("--out", default=None,
                      help="where to build folders (default: ./snapshots/"
                      "<task>/ in the current directory)")
  parser.add_argument("--entry", default=str(repo),
                      help="the harness entry (default: this repository)")
  parser.add_argument("--kit", default=str(repo.parent / "ple"),
                      help="the PLE kit checkout (default: ../ple)")
  parser.add_argument("--container", default=None,
                      help="container folder name under --snaps")
  parser.add_argument("--start", default=None,
                      help='run start "DD HH:MM" (default: first traffic line)')
  parser.add_argument("--run", action="store_true",
                      help="grade the folders; code-graded tasks only")
  parser.add_argument("--csv", default=None, help="collect scores into a CSV")
  parser.add_argument("--trajectory", default=None,
                      help="task trajectory.json for tokens (default: the"
                      " entry's artifacts/<task>/trajectory.json)")
  parser.add_argument("--final-message", default=None,
                      help="file whose content is written as final_message.md")
  args = parser.parse_args(argv)

  snaps = pathlib.Path(args.snaps).expanduser()
  traffic_path = pathlib.Path(args.traffic).expanduser()
  index_path = pathlib.Path(args.index).expanduser() if args.index else (
      snaps / "index.txt")
  entry = pathlib.Path(args.entry).expanduser().resolve()
  kit = pathlib.Path(args.kit).expanduser().resolve()
  out_root = pathlib.Path(args.out).expanduser() if args.out else (
      pathlib.Path.cwd() / "snapshots" / args.task)
  if not (entry / "submission.yaml").is_file():
    sys.exit(f"no submission.yaml in entry {entry}")

  container = find_container(snaps, args.task, args.container)
  container_dir = snaps / container
  index = load_index(index_path)
  calls = load_traffic(traffic_path)
  if args.start:
    match = re.match(r"^(\d{2}) (\d{2}):(\d{2})$", args.start)
    if not match:
      sys.exit(f"--start must look like 'DD HH:MM', got {args.start!r}")
    start_minute = int(match.group(1)) * 1440 + int(match.group(2)) * 60 \
        + int(match.group(3))
  elif calls:
    start_minute = calls[0]["day"] * 1440 + calls[0]["minute"]
  else:
    start_minute = None

  dev_set = load_dev_set(kit)
  grading = dev_set.get(args.task)
  if args.run and grading != "checks":
    sys.exit(
        f"{args.task}: grading is {grading or 'unknown'} in the kit's dev set;"
        " --run grades code-graded (checks) tasks only, never a judge task")
  final_message = None
  if args.final_message:
    final_message = pathlib.Path(args.final_message).read_text(
        encoding="utf-8", errors="replace")

  tokens = task_tokens(entry, args.task, args.trajectory)
  model = submission_model(entry)
  key = run_report.price_key(model)
  cost = run_report.cost_usd(
      {"input": tokens["prompt"], "cache": tokens["cached"],
       "output": tokens["output"]}, run_report.PAID_USD_PER_1M, key
  ) if tokens and key else None

  snapshots = []
  for path in sorted(container_dir.iterdir()):
    parsed = parse_snapshot_name(path.name)
    if parsed and path.is_file():
      snapshots.append((parsed, path))
  if not snapshots:
    sys.exit(f"no <DD_HHMM>.tgz snapshots in {container_dir}")

  rows = []
  for (day, minute), path in snapshots:
    snap_name = path.name
    hhmm = f"{minute // 60:02d}{minute % 60:02d}"
    files, skipped = read_snapshot(path)
    if skipped:
      print(f"snapshot {snap_name}: skipped unsafe paths: {skipped}")
    if not files:
      print(f"snapshot {snap_name}: no deliverable files — listed, no folder"
            " built")
      continue
    folder = out_root / f"{day:02d}_{hhmm}"
    build_folder(folder, args.task, files, entry, final_message)
    run_dir = folder / "run"
    command = grading_command(folder, kit, run_dir)
    print(f"snapshot {snap_name}: {len(files)} file(s) -> {folder}")
    print(f"  grade: {command}")
    if args.run:
      result = subprocess.run(
          ["uv", "run", "python", "eval/run.py", "--artifacts", str(folder),
           "--out", str(run_dir)], cwd=kit, check=False)
      print(f"  grading exit status: {result.returncode}")
    if start_minute is not None:
      minutes = (day * 1440 + minute) - start_minute
    else:
      minutes = None
    cumulative = index.get((hhmm, container))
    if cumulative is None and calls:
      cumulative = sum(
          1 for call in calls
          if (call["day"], call["minute"]) <= (day, minute))
    score = metrics = None
    results_path = run_dir / "results.json"
    if results_path.is_file():
      data = collect_results.load_json(results_path)
      for row in data.get("tasks") or []:
        if isinstance(row, dict) and row.get("id") == args.task:
          score = row.get("score")
          if not isinstance(score, (int, float)) or isinstance(score, bool):
            score = None
          trial = run_dir / row["trial"] if row.get("trial") else None
          metrics = collect_results.load_json(
              trial / "verifier" / "metrics.json") if trial else {}
    rows.append(collect_row(args.task, snap_name, minutes, cumulative, tokens,
                            cost, metrics or {}, score))

  if args.csv:
    write_csv(args.csv, rows)
    print(f"wrote {args.csv} ({len(rows)} row(s))")
  return 0


if __name__ == "__main__":
  sys.exit(main())
