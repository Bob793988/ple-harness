# Failure analysis — checks batch 1 (D4)

Run: `~/ple/runs/ple-harness-20261220-183640` (gemini-flash-lite, 6 checks
tasks, 21,600 s limit each). Sub-score data in the table comes from each
task's `paper_score.json`, delivered by the lead; the transcript columns
(seconds, model calls, FINALIZE, fix rounds) are filled by the read-only
`scripts/batch1_analysis.py` when it is run against the trial dirs.

## 1. Per-task table (paper_score.json, delivered by the lead)

| id | score | items | key sub-scores | failure class | notes |
|---|---|---|---|---|---|
| wind-diaphragm-shear | 0.051 | 7 | p~0.13, mean_h 0.21, hard_feasible_all **False**, O_raw 1.00 | **hard-constraint violation (G=0)** | design fully optimized (O_raw 1.00) but infeasible; verifier PASSed it |
| seismic-diaphragm-shear | 0.158 | 7 | p 0.395, mean_h 0.449, **G_rate 0.000**, O' 0.589 | **hard-constraint violation (G_rate=0)** | verifier PASSed it |
| roof-deck-design | 0.086 | 6 | p~0.21, mean_h 0.143, feasible_all **False**, O_raw 0.814 | **hard-constraint violation (G=0)** | strong optimization, infeasible; verifier PASSed it |
| frame-extension-method | 0.216 | 31 | p 0.56, frac_full_compliance **0**, O 0.588 | **per-item compliance gaps** | no item fully compliant; spread across 31 checks |
| heat-rejection-life-cycle-cost | 0.207 | 2 | package_ok **False**; forfeited R08 R09 R11 R12 R14; uncounted H06_max_cycles, H10_siting, H13_motor_efficiency | **requirements missing from the register deliverable** | the zip itself was fine (`S22_deliverable_format: true`); `package_ok` only means "every plant passed every hard check", and the forfeited ids are requirements absent from the register (corrected 2026-12-22) |
| cooling-water-flush-plan | 0.000 | - | 429 quota mid-task | **quota (external, not a harness defect)** | |

Seconds / model calls / FINALIZE / verifier-fix-round columns are not in
paper_score.json; `scripts/batch1_analysis.py` fills them from the trial
dirs when the lead runs it. The verdicts that matter are already known:
**the verifier returned PASS on wind, seismic and roof — all with G=0.**

## 2. Headline: the hard-constraint gate is the cause, not the clock

**0 of 5 graded tasks cleared the hard-constraint gate, so 60% of the score
(`0.6 * G * O'`) is unreachable; every point earned comes from `0.4 * p`.**
The verifier PASSes infeasible designs — on wind, seismic and roof it said
PASS while the grader's `feasible_all` / `G_rate` was 0. The work itself is
often strong (O_raw 1.00, 0.814, 0.588): the agents optimize well but never
prove feasibility against the task's hard limits, and nothing in the harness
forces them to. "Stops early" (part 2 below) is a symptom; the gate is the
cause. The mechanical exit-path analysis stands: all harness exits are
model-declared (`agent()` returns on the first self-declared summary,
harness.py:425-432; a single verifier PASS closes the loop, harness.py:521;
finalize returns DONE, harness.py:536-540) — but raising the time spent only
helps once a run's objective includes the gate.

## 3. Proposed harness changes, prioritized (NOT implemented; lead approval)

**P0 — HARD-CONSTRAINT LEDGER (new, top priority).** The worker extracts
every hard limit in the task files (every "shall / max / min / capacity /
code check") into a ledger file under /tmp before designing: one row per
limit with id, source clause, demand, capacity, ratio, pass — each ratio
computed by code, not by hand. The design is not "done" until every ratio is
<= 1. The verifier then recomputes the ledger independently from the source
files and FAILs on any ratio > 1 or any limit missing from the ledger.
- *Expected effect*: directly attacks the observed failure (0/5 through the
  gate; 60% of score unreachable). Feasibility becomes an explicit,
  verifiable artifact instead of an implicit hope.
- *Cheap test*: wind + seismic (the two G_rate=0 tasks); measure
  feasible_all / G_rate before vs after; one evening.

**P0b — REQUIREMENTS REGISTER RECALL (corrected 2026-12-22).** The original
"packaging" reading of heat was wrong: `package_ok=False` only means "every
plant passed every hard check", and the zip was fine
(`S22_deliverable_format: true`). The 16 forfeited ids are requirements
MISSING FROM THE REGISTER DELIVERABLE — a constraint counts only if the
design satisfies it AND the requirement is cited in the register file. Our
register's hard-requirement recall was 0.24-0.40 across the four scored
tasks; registering everything already satisfied would raise p by 1.3x-2.6x
with no better engineering.
- *Expected effect*: lifts the 0.4*p term directly; G still needs every hard
  check to pass physically (D8 register-first targets exactly this).
- *Cheap test*: re-run the scored tasks with the register-first prompt; log
  `register: rows docs_cited docs_uncited dead_cited`; compare p.

**P1/P2 — keep as secondary (time-to-score), gated by the ledger.** The
checkpoint rounds (P1) and the summary-blind second verifier pass (P2) only
pay once the run's objective includes the hard-constraint gate; they convert
idle budget into deeper checks *after* P0 makes feasibility the goal.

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
