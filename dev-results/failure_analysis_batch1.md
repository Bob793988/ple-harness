# Failure analysis — checks batch 1 (D4)

Run: `~/ple/runs/ple-harness-20261220-183640` (gemini-flash-lite, 6 checks
tasks, 21,600 s limit each). Table data is produced by
`scripts/batch1_analysis.py` (read-only) and pasted below when available.

## 1. Per-task table

<!-- PENDING: paste the output of
     python3 scripts/batch1_analysis.py ~/ple/runs/ple-harness-20261220-183640 -->

## 2. Why runs ended before 9% of the budget

Every exit in the harness is **model-declared, none time-driven**, so a
confident agent finishes in minutes regardless of a 6-hour budget:

1. The worker's loop exits on its **first self-declared summary**. In
   `agent()` (harness.py:425-432): the reply loop returns as soon as the
   model produces non-cut text with no pending tool calls —
   `if wrap_up or (message.content and not cut) or nudges == MAX_NUDGES: return text`.
   Nothing schedules further work; the wrap-up threshold
   (`until(CHECK_SHARE)`, 25% of budget remaining, harness.py:504) only
   *shortens* a step that runs long, it never extends one that ends early.
2. The verifier runs **once** and a PASS closes the loop: harness.py:521,
   `if verdict.strip("*_. \r\n\t").upper() in ("", "PASS") or not time_for(WRAP_UP_SEC): break`.
   `MAX_FIX_ROUNDS = 2` (harness.py:82) only binds when the verifier returns
   FAIL **and** time remains before `CHECK_SHARE/2` (harness.py:505-506) —
   a PASS on the first verdict means zero fix rounds and an immediate exit.
3. The finalize turn (harness.py:536-540) then runs and typically replies
   `DONE`, ending the session.

So the expected profile for a mid-scoring task is: one plan, one continuous
worker turn that ends when the model *says* it is done, one verifier PASS,
one finalize `DONE` — seconds used is a property of the model's confidence,
not of the task's difficulty. The verifier is the only quality gate, and it
shares the worker's blind spots (it reads the worker's summary first). The
per-task table (part 1) tests this profile: FINALIZE should have fired in
every task, and non-PASS verifier lines should be rare.

## 3. Two proposed harness changes (NOT implemented; need lead approval)

**P1 — scheduled checkpoint rounds (convert idle budget into self-checks).**
After the worker's summary, while more than a floor (e.g. 40% of budget)
remains and a new counter `MAX_QUALITY_ROUNDS` (default 2) is not exhausted,
re-prompt the worker: "Re-open every deliverable and recompute each key
number independently from the source files; fix any discrepancy; then
re-summarize." Verifier fix rounds run as today afterwards.
- *Expected effect*: targets the top score-killers (arithmetic slips, unit
  errors, wrong clause lookups) with independent recomputation instead of
  trust; the 91% idle budget pays for it, so score should rise at zero risk
  to the time limit.
- *Cheap test*: 2 mid-scoring checks tasks, A/B with the counter at 0 vs 2;
  measure delta-score and delta-tokens. One evening on the Mac.

**P2 — second verifier pass with a fresh lens before allowing early exit.**
Before accepting a PASS, run a second verifier whose prompt forbids reading
the worker's summary and requires recomputing the task's key numbers from
the raw source files. Only two consecutive PASSes end the run; any finding
routes into the existing fix rounds.
- *Expected effect*: the current verifier sees the worker's narrative first,
  which anchors it (it grades whether the work *matches the summary*). A
  summary-blind pass re-derives ground truth and catches numbers that are
  internally consistent but wrong against the sources.
- *Cheap test*: same 2 tasks; measure how often pass-2 overturns pass-1 and
  whether the resulting fixes raise the grader's score.

P1 and P2 compose: P2 guards the exit of each P1 checkpoint.
