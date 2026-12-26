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

"""Tests for scripts/grade_snapshots.py.

Besides synthetic fixtures, the packing round-trip runs on a REAL stored
artifact folder of this repository (artifacts/<task>/files/): the folder is
turned into a snapshot tarball and back, and the result must be byte-identical
in files/ with manifest blob ids matching the stored export's manifest.json.
When a PLE kit checkout is available, `kit artifacts` must accept the rebuilt
folder as far as that runs without a key.
"""

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tarfile
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location(
    "grade_snapshots", HERE / "grade_snapshots.py"
)
grade_snapshots = importlib.util.module_from_spec(spec)
spec.loader.exec_module(grade_snapshots)

RESULTS = []


def check(name, cond):
  RESULTS.append((name, bool(cond)))


def make_tgz(path, members):
  """Writes a snapshot tarball; members maps name -> bytes or None for a
  symlink."""
  with tarfile.open(path, "w:gz") as tar:
    for name, data in members.items():
      if data is None:
        info = tarfile.TarInfo(name)
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
      else:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))


def find_kit():
  """Locates a PLE kit checkout, or None."""
  candidates = [os.environ.get("PLE_KIT"), REPO.parent / "ple",
                REPO.parent / "google-research__ple",
                REPO.parent / "github__google-research__ple"]
  for candidate in candidates:
    if candidate and (pathlib.Path(candidate) / "kit" / "artifacts.py").is_file():
      return pathlib.Path(candidate)
  return None


def stored_artifact_task():
  """Finds a real stored artifact task folder with deliverable files."""
  artifacts = REPO / "artifacts"
  if not artifacts.is_dir():
    return None
  for task_dir in sorted(artifacts.iterdir()):
    files = task_dir / "files"
    if files.is_dir() and any(p.is_file() for p in files.rglob("*")):
      return task_dir.name
  return None


def main() -> int:
  with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)

    # git blob ids: the empty blob is the well-known git value.
    check("empty blob id",
          grade_snapshots.git_blob_id(b"") ==
          "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")

    # snapshot name parsing
    check("snapshot name 26_0930.tgz",
          grade_snapshots.parse_snapshot_name("26_0930.tgz") == (26, 570))
    check("snapshot name bad hour",
          grade_snapshots.parse_snapshot_name("26_2460.tgz") is None)
    check("snapshot name wrong pattern",
          grade_snapshots.parse_snapshot_name("notes.txt") is None)

    # path safety
    check("excluded: .. traversal",
          grade_snapshots.excluded("app/../evil"))
    check("excluded: absolute path", grade_snapshots.excluded("/abs/path"))
    check("excluded: backslash", grade_snapshots.excluded("a\\b"))
    check("excluded: .git dir", grade_snapshots.excluded("app/.git/config"))
    check("excluded: .gitignore", grade_snapshots.excluded("app/.gitignore"))
    check("excluded: .DS_Store", grade_snapshots.excluded("app/.DS_Store"))
    check("excluded: AppleDouble", grade_snapshots.excluded("app/._file"))
    check("allowed: normal deliverable",
          not grade_snapshots.excluded("app/files/x/output/solution.py"))

    # snapshot reading: unsafe and non-regular members are skipped
    snap = root / "26_0930.tgz"
    make_tgz(snap, {
        "app/files/x/output/solution.py": b"print('ok')\n",
        "../evil": b"nope",
        "/abs": b"nope",
        "app/.git/config": b"nope",
        "app/link": None,
    })
    files, skipped = grade_snapshots.read_snapshot(snap)
    check("read_snapshot keeps only the safe regular file",
          files == {"app/files/x/output/solution.py": b"print('ok')\n"})
    check("read_snapshot lists skipped paths",
          set(skipped) == {"../evil", "/abs", "app/.git/config", "app/link"})

    # index.txt and flex_traffic.log parsing, malformed lines skipped
    index = root / "index.txt"
    index.write_text("09:30 cont-a 42\nbad line\n09:31 cont-b 7\n")
    check("index parsed", grade_snapshots.load_index(index) ==
          {("0930", "cont-a"): 42, ("0931", "cont-b"): 7})
    traffic = root / "flex_traffic.log"
    traffic.write_text(
        "26 09:28:00 gemini-3.8-flash standard 1000 600 200\n"
        "garbage\n"
        "26 09:29:30 gemini-3.8-flash standard 1000 600 200\n")
    calls = grade_snapshots.load_traffic(traffic)
    check("traffic parsed two calls", len(calls) == 2)
    check("traffic fields", calls[0]["day"] == 26 and
          calls[0]["minute"] == 568 and calls[0]["prompt"] == 1000 and
          calls[0]["cached"] == 600 and calls[0]["output"] == 200 and
          calls[0]["model"] == "gemini-3.8-flash standard")

    # container matching
    snaps = root / "snaps"
    (snaps / "my-task__Ab12").mkdir(parents=True)
    check("container unique match",
          grade_snapshots.find_container(snaps, "my-task") == "my-task__Ab12")
    (snaps / "my-task__Cd34").mkdir()
    try:
      grade_snapshots.find_container(snaps, "my-task")
      check("container ambiguous exits", False)
    except SystemExit:
      check("container ambiguous exits", True)
    check("container explicit",
          grade_snapshots.find_container(snaps, "my-task",
                                         "my-task__Cd34") == "my-task__Cd34")

    # dev set parsing: grading modes per task
    kit = root / "kit"
    (kit / "eval").mkdir(parents=True)
    (kit / "eval" / "dev_set.yaml").write_text(
        "tasks:\n- id: task-a\n  grading: checks\n- id: task-b\n"
        "  grading: rubric\n- id: task-c\n  grading: checks-judge\n")
    dev = grade_snapshots.load_dev_set(kit)
    check("dev set grading modes", dev == {"task-a": "checks", "task-b":
          "rubric", "task-c": "checks-judge"})

    # task tokens from a trajectory's final_metrics
    entry = root / "entry"
    (entry / "artifacts" / "task-a").mkdir(parents=True)
    (entry / "submission.yaml").write_text(
        "name: x\nmodel_api: gemini/gemini-3.8-flash\n")
    (entry / "artifacts" / "task-a" / "trajectory.json").write_text(json.dumps(
        {"final_metrics": {"total_prompt_tokens": 100,
                           "total_cached_tokens": 40,
                           "total_completion_tokens": 10}}))
    check("task tokens from trajectory",
          grade_snapshots.task_tokens(entry, "task-a") ==
          {"prompt": 100, "cached": 40, "output": 10})
    check("task tokens missing -> None",
          grade_snapshots.task_tokens(entry, "task-b") is None)

    # --run refuses a judge task
    (snaps / "my-task__Ab12" / "26_0930.tgz").write_bytes(snap.read_bytes())
    try:
      grade_snapshots.main([
          "--task", "task-b", "--container", "my-task__Ab12",
          "--snaps", str(snaps), "--traffic", str(traffic),
          "--out", str(root / "out"), "--entry", str(entry),
          "--kit", str(kit), "--run"])
      check("--run refuses judge task", False)
    except SystemExit:
      check("--run refuses judge task", True)

    # empty snapshot is listed, no folder built
    empty_snaps = root / "snaps-empty"
    (empty_snaps / "cont").mkdir(parents=True)
    make_tgz(empty_snaps / "cont" / "26_1000.tgz", {})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
      grade_snapshots.main([
          "--task", "task-a", "--container", "cont", "--snaps",
          str(empty_snaps), "--traffic", str(traffic), "--out",
          str(root / "out-empty"), "--entry", str(entry), "--kit", str(kit)])
    check("empty snapshot listed as no deliverable",
          "no deliverable" in buf.getvalue())
    check("empty snapshot builds no folder",
          not (root / "out-empty").exists())

    # CSV collection from a simulated grading run
    run_dir = root / "out-csv" / "26_0930" / "run"
    trial = run_dir / "attempt1/jobs/dev/task-a__T1"
    (trial / "verifier").mkdir(parents=True)
    (run_dir / "results.json").write_text(json.dumps({"tasks": [
        {"id": "task-a", "score": 0.5, "measured": True,
         "trial": "attempt1/jobs/dev/task-a__T1"}]}))
    (trial / "verifier" / "metrics.json").write_text(json.dumps(
        {"mean_p": 0.7, "hard_gate_rate": 1.0, "objective_raw": 0.4}))
    csv_path = root / "scores.csv"
    with contextlib.redirect_stdout(io.StringIO()):
      grade_snapshots.main([
          "--task", "task-a", "--container", "my-task__Ab12", "--snaps",
          str(snaps), "--traffic", str(traffic), "--out", str(root / "out-csv"),
          "--entry", str(entry), "--kit", str(kit), "--csv", str(csv_path),
          "--start", "26 09:00"])
    lines = csv_path.read_text().strip().splitlines()
    check("csv header", lines[0].startswith("task,snapshot,minutes_since_start"))
    row = lines[1]
    # cost: ((100-40)*0.75 + 10*3.75 + 40*0.075) / 1e6 = 0.0000855 -> 0.0001
    check("csv row values", row == "task-a,26_0930.tgz,30.0,2,100,40,10,"
          "0.0001,0.700,1.000,0.400,0.500")

    # REAL round-trip: a stored artifact folder -> snapshot -> back.
    task = stored_artifact_task()
    if task is None:
      check("real stored artifact folder found", False)
    else:
      check("real stored artifact folder found", True)
      origin = REPO / "artifacts" / task
      real_snaps = root / "snaps-real"
      (real_snaps / "real-container").mkdir(parents=True)
      make_tgz(real_snaps / "real-container" / "26_0930.tgz", {
          p.relative_to(origin / "files").as_posix(): p.read_bytes()
          for p in (origin / "files").rglob("*") if p.is_file()})
      out = root / "out-real"
      buf = io.StringIO()
      with contextlib.redirect_stdout(buf):
        grade_snapshots.main([
            "--task", task, "--container", "real-container", "--snaps",
            str(real_snaps), "--traffic", str(traffic), "--out", str(out),
            "--entry", str(REPO), "--kit", str(kit)])
      rebuilt = out / "26_0930" / "artifacts" / task / "files"
      original = {p.relative_to(origin / "files").as_posix(): p.read_bytes()
                  for p in (origin / "files").rglob("*") if p.is_file()}
      back = {p.relative_to(rebuilt).as_posix(): p.read_bytes()
              for p in rebuilt.rglob("*") if p.is_file()}
      check("round-trip byte-identical in files/", original == back)
      check("round-trip prints a grading command",
          "eval/run.py --artifacts" in buf.getvalue())
      check("round-trip copies submission.yaml",
          (out / "26_0930" / "submission.yaml").is_file())
      # manifest blob ids must match the stored export's manifest.json
      stored = json.loads((REPO / "artifacts" / "manifest.json").read_text())
      manifest = json.loads((out / "26_0930" / "artifacts" /
                             "manifest.json").read_text())
      check("manifest blob ids match the stored export",
            manifest["tasks"][task]["files"] ==
            stored["tasks"][task]["files"])
      # kit acceptance, as far as it runs without a key
      kit_path = find_kit()
      if kit_path is None:
        print("note: no PLE kit checkout; kit artifacts acceptance not run")
      else:
        import subprocess
        try:
          result = subprocess.run(
              ["uv", "run", "--project", str(kit_path), "python", "-m", "kit",
               "artifacts", str(out / "26_0930")],
              capture_output=True, text=True, cwd=kit_path, timeout=600)
        except OSError as exc:
          print(f"note: kit artifacts acceptance not run ({exc})")
        else:
          check("kit artifacts accepts the rebuilt folder",
                result.returncode == 0 and f"ok       {task}" in result.stdout)

  failed = [name for name, ok in RESULTS if not ok]
  for name, ok in RESULTS:
    print(("PASS " if ok else "FAIL ") + name)
  print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
  return 1 if failed else 0


if __name__ == "__main__":
  sys.exit(main())
