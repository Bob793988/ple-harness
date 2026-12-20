# Failure-analysis notes (append-only; writeup source material)

## 2026-12-20 — free-tier quota exhaustion (D3, first 3.8-flash batch)

Free-tier quota exhaustion mid-task produced a 0-file deliverable after 20
calls on wind-diaphragm-shear; not-started guard correctly triggered retries
on the other 5 tasks.
