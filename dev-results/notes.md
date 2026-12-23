# Failure-analysis notes (append-only; writeup source material)

## 2026-12-20 — free-tier quota exhaustion (D3, first 3.8-flash batch)

Free-tier quota exhaustion mid-task produced a 0-file deliverable after 20
calls on wind-diaphragm-shear; not-started guard correctly triggered retries
on the other 5 tasks.

2026-12-21 (D7): self-audited ledger passed 100% while the grader found hard violations: model-written checks inherit the model's blind spots; deterministic extraction is required. (Superseded same day: D7's text-scan could not read docx/xlsx/dxf, the cap dropped governing documents, and its package-fix loop false-alarmed on placeholder filenames - closed as superseded by D8.)

2026-12-22 (correction): heat's `package_ok=False` was NOT a packaging fault. The zip was fine (`S22_deliverable_format: true`); `package_ok` only means "every plant passed every hard check". The 16 forfeited ids are requirements MISSING FROM THE REGISTER DELIVERABLE. Register-first (D8) targets this: recall in our register was 0.24-0.40 across the scored tasks, and registering everything already satisfied would raise the 0.4*p term by 1.3x-2.6x.
