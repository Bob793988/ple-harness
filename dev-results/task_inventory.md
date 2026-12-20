# Dev task inventory

One row per public dev task. `world`/`cpus`/`memory_mb` come from each
task's `task.toml`; they read `?` when this file was generated without
the task cache (rerun `scripts/task_inventory.py` on the Mac to fill
them). `last score` is the latest measured run in `dev-results/`.

| id | domain | grading | world | cpus | memory_mb | last score | judge used | status |
|---|---|---|---|---|---|---|---|---|
| data-hall-mep-routing | Mechanical engineering | checks | ? | ? | ? | 0.000 (dev-results-batch1.json) | gemini-flash-lite-latest | measured |
| fire-test-validation-memo | Mechanical engineering | rubric | ? | ? | ? | 1.000 (dev-results-20261219-mv-fire-solar.json) | gemini-flash-lite-latest | measured |
| data-hall-mep-routing-offset | Mechanical engineering | checks | ? | ? | ? | 0.000 (dev-results-batch1.json) | gemini-flash-lite-latest | measured |
| eor-review-corrections | Structural engineering | checks-judge | ? | ? | ? | 0.000 (results-20261217-010502.json) | gemini-flash-lite-latest | measured |
| foundation-strategy | Civil engineering | checks-judge | ? | ? | ? | 0.141 (dev-results-20261219-night-eec-fs.json) | gemini-flash-lite-latest | measured |
| landscape-sheet-revision | Civil engineering | rubric | ? | ? | ? | 0.052 (results-20261216-231025.json) | gemini-flash-lite-latest | measured |
| data-center-site-model | Civil engineering | checks | ? | ? | ? | 0.000 (dev-results-batch3.json) | gemini-flash-lite-latest | measured |
| engineers-estimate-check | Civil engineering | rubric | ? | ? | ? | 0.087 (dev-results-20261219-night-eec-fs.json) | gemini-flash-lite-latest | measured |
| footing-settlement-verification | Civil engineering | rubric | ? | ? | ? | 0.468 (dev-results-batch3.json) | gemini-flash-lite-latest | measured |
| solar-supplemental-review | Electrical engineering | rubric | ? | ? | ? | 0.000 (dev-results-20261219-mv-fire-solar.json) | gemini-flash-lite-latest | measured |
| solar-witness-test-package | Electrical engineering | rubric | ? | ? | ? | - | - | never run |
| frame-extension-method | Civil engineering | checks | ? | ? | ? | - | - | never run |
| fire-solve-convergence | Mechanical engineering | rubric | ? | ? | ? | - | - | never run |
| les-mesh-resolution | Mechanical engineering | rubric | ? | ? | ? | - | - | never run |
| mv-conveyance-study | Electrical engineering | checks | ? | ? | ? | 0.039 (dev-results-20261219-mv-fire-solar.json) | gemini-flash-lite-latest | measured |
| data-hall-device-takeoff | Electrical engineering | checks | ? | ? | ? | - | - | never run |
| division-26-specifications | Electrical engineering | checks | ? | ? | ? | - | - | never run |
| heat-rejection-life-cycle-cost | Mechanical engineering | checks | ? | ? | ? | - | - | never run |
| cooling-water-flush-plan | Mechanical engineering | checks | ? | ? | ? | - | - | never run |
| wind-diaphragm-shear | Structural engineering | checks | ? | ? | ? | - | - | never run |
| seismic-diaphragm-shear | Structural engineering | checks | ? | ? | ? | - | - | never run |
| roof-deck-design | Structural engineering | checks | ? | ? | ? | - | - | never run |
| fill-compaction-acceptance | Civil engineering | rubric | ? | ? | ? | - | - | never run |
| shoring-design-verification | Civil engineering | rubric | ? | ? | ? | - | - | never run |
| emergency-spillway-check | Civil engineering | rubric | ? | ? | ? | - | - | never run |
| pre-application-capacity-response | Electrical engineering | rubric | ? | ? | ? | - | - | never run |
| permission-to-operate-memo | Electrical engineering | rubric | ? | ? | ? | - | - | never run |
| backfeed-energization-reply | Electrical engineering | rubric | ? | ? | ? | - | - | never run |
| lv-cable-sizing | Electrical engineering | checks-judge | ? | ? | ? | - | - | never run |

## Summary

- Tasks needing a world image (MCP servers): 0 of 29 known from the cache; rerun on the Mac for the exact count.
- Lightest pilot candidates (already measured, shortest time limit): data-hall-mep-routing, fire-test-validation-memo, data-hall-mep-routing-offset; footing-settlement-verification is the one whose image is already
  built.
- Never run (18): solar-witness-test-package, frame-extension-method, fire-solve-convergence, les-mesh-resolution, data-hall-device-takeoff, division-26-specifications, heat-rejection-life-cycle-cost, cooling-water-flush-plan, wind-diaphragm-shear, seismic-diaphragm-shear, roof-deck-design, fill-compaction-acceptance, shoring-design-verification, emergency-spillway-check, pre-application-capacity-response, permission-to-operate-memo, backfeed-energization-reply, lv-cable-sizing.
