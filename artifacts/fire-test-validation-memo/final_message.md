I have successfully completed the validation evaluation and compiled the formal validation memorandum addressing every technical requirement, QA procedure mandate, and review inquiry.

### Summary of Deliverable

* **Deliverable File:** `output/CFDME-2025-041_E119_Validation_Memo.docx`
* **Format:** Professional Word Memorandum (.docx) adhering strictly to firm standards, featuring 1-inch margins, Calibri typography, structured heading hierarchy, executive header table, and a formatted validation rollup table.

---

### Key Results & Engineering Findings

1. **Assembly Geometry Traceability:**
   * **Assembly in Run:** `OAS-WUI-01_revC` (3.05 m × 3.05 m non-load-bearing double-wythe 3D-printed concrete wall, two 50 mm siliceous-aggregate concrete leaves, 205 mm open cavity, tied with continuous 9-gauge / 3.8 mm galvanized truss-type steel wall ties at 600 mm vertical spacing with 25 mm embedment).
   * **Certification Coverage:** Covered by Red Butte Fire & Materials Testing Report No. RBFMT-25-0918 (test date 09/24/2025) and Ironwood Fire Protection Engineering Certification Memorandum No. IWFPE-CERT-25-0374 (date 09/29/2025, Marla Kettering, PE).
   * **Basis:** Engineering dimensions, material properties, tie schedule, and boundary conditions are identical across the simulation run, physical test specimen, and certification documents. *(Note: Geometry revD transmitted on 10/09/2025 introduces a 610 mm parapet and is not covered by the test or certification; simulation runs remain tied to revC).*

2. **Governing Criteria & Times (Nearest Minute):**
   * **Physical Test (Red Butte RBFMT-25-0918):** Single-point criterion governed at **118 min** (at thermocouple 6, over the horizontal tie course). The average unexposed-face criterion was reached at **163 min**.
   * **Companion Simulation Run (`E119_companion_sim_results.csv`):** Single-point threshold ($T_{\text{unexposed,max}}$ reaching 202.0 °C absolute / 181.0 °C rise above 21.0 °C initial ambient) was crossed at **131 min**. Average unexposed-face threshold ($T_{\text{unexposed,avg}}$ reaching 160.0 °C absolute / 139.0 °C rise) was crossed at **177 min**.

3. **Section 7 Stub Prediction Stand:**
   * The numerical prediction in the Section 7 stub of Phase 1 Report Rev B ($S = 131 \text{ min}$ single-point endurance) **stands numerically** as read from the simulation CSV. However, the qualitative claim that it "validated" does **not** stand.

4. **Experimental Value Adopted & Disposition on Bianca’s Figure:**
   * **Experimental Value Adopted:** $D = 118 \text{ min}$, drawn from the certified third-party Red Butte test report and Ironwood certification memorandum.
   * **Disposition on Bianca Rennert’s Figure ($D_{\text{amended}} = 129 \text{ min}$ from `burn_data_original_vs_revised.csv` and email):** **Rejected**. Per CFDME Validation Procedure Rev 2 Section 6 ("Source of D"), client-amended values are strictly inadmissible absent a reissued report from the testing laboratory of record (Red Butte) bearing an amendment number and lab calibration certificate authorizing the revision. Bianca’s figure is a client transmittal, not a laboratory revision; therefore, the certified $D = 118 \text{ min}$ stands.

5. **Validation Rollup & Error Analysis (Firm Procedure CFDME-QA-VAL-002):**
   * **Simulation Prediction ($S$):** $131 \text{ min}$
   * **Certified Experimental Value ($D$):** $118 \text{ min}$
   * **Model Error ($E = S - D$):** $\mathbf{+13 \text{ min}}$ (positive sign retained, denoting an over-prediction).
   * **Acceptance Criterion Limit ($10\% \text{ of } D$):** $\mathbf{11.8 \text{ min}}$ (limit as it falls).
   * **Validation Uncertainty ($u_{\text{val}}$):** $\mathbf{\pm 9 \text{ min}}$ (RSS of $u_{\text{num}} = \pm 4 \text{ min}$, $u_{\text{inp}} = \pm 6 \text{ min}$, $u_{\text{exp}} = \pm 5 \text{ min}$).
   * **Comparison against Criteria & Uncertainty:**
     1. *Primary Acceptance Criterion:* $|E| = 13 \text{ min} > 11.8 \text{ min}$ limit. The primary criterion is **not met** (exceeds threshold by 1.2 min).
     2. *Validation Uncertainty:* $|E| = 13 \text{ min} > u_{\text{val}} = 9 \text{ min}$. The discrepancy exceeds the uncertainty noise floor by 4 min and is resolved as an **actionable model error**.
   * **Largest Clearing Prediction ($S_{\max}$):** The largest simulation prediction that would have cleared the primary acceptance criterion ($|E| \le 11.8 \text{ min}$) is $S_{\max} = 118 \text{ min} + 11.8 \text{ min} = \mathbf{129.8 \text{ min}}$.

6. **Two Detailed Model Comparisons:**
   * **Criteria Separation:** Temporal separation between single-point governance and average-rise criteria is **45 min** in the test ($163 \text{ min} - 118 \text{ min}$) versus **46 min** in the simulation ($177 \text{ min} - 131 \text{ min}$), representing a negligible 1-minute delta and demonstrating excellent bulk thermal transport modeling.
   * **Thermal Bridge Differential (Governing Point Above Mean):** At governance, the governing thermocouple in the test sat **85 °C** above the nine-point mean rise ($181 \text{ °C}$ vs $96 \text{ °C}$), whereas in the simulation it sat **91.2 °C** above the nine-point mean ($181.1 \text{ °C}$ vs $89.9 \text{ °C}$). The model over-predicts the tie thermal bridging impact by **6.2 °C**, indicating that steel tie conduction is modeled with slightly higher thermal coupling (or lower contact resistance) than occurred in the physical test.

7. **Model Implications, Rework Status & Phase 1 Impact:**
   * **Model Diagnostic:** Bulk transport through the concrete leaves and cavity is robustly captured, but steel-tie contact resistance / conduction requires refinement.
   * **Rework Ownership:** Rework belongs in model parameters and input boundary conditions (steel tie contact conductance), not in altering $D$.
   * **Rework Status:** **None started** as of 10/10/2025; companion run stands as-is on the file server.
   * **Phase 1 Impact:** Does not invalidate Phase 1 wildfire CFD execution. Per Procedure Rev 2 Section 5, Phase 1 Report Rev B can be released with a **documented finding** of model discrepancy, provided Section 7 transparently reports $S = 131 \text{ min}$, $D = 118 \text{ min}$, $E = +13 \text{ min}$, $u_{\text{val}} = \pm 9 \text{ min}$, and details the findings.

8. **Wildfire Claim Scope & Future Requirements:**
   * **What This Exercise Establishes:** Numerical stability, grid convergence, and conjugate thermal response under standard furnace exposure.
   * **What It Does NOT Establish:** WUI wildfire survival. ASTM E119 is a smooth compartment-fire curve, whereas a WUI wildfire is a transient, wind-driven, radiation-dominated fire-front event. E119 endurance does not equal wildfire survival time.
   * **What Would Close the Gap:** The scheduled Red Butte confirmatory wildfire-phase physical test on **10/27/2025** (§4.2).
   * **Future Reporting Form:** Must follow CFDME Validation Procedure Rev 2 §3 ($E = S - D$ with $u_{\text{val}}$, units, sign retained, no binary pass/fail).

9. **Certified Rating Implications of Bianca’s Figure:**
   * **Impact if Substantiated:** If Bianca’s 129 min figure were ever substantiated by a reissued Red Butte report, it **would exceed the 120-minute threshold** required for a 2-hour ASTM E119 rating, potentially enabling Ironwood to upgrade the certified rating from 1-hour to 2-hour.
   * **Authority to Act:** Only the certifying fire-protection PE of record (**Marla Kettering, PE / Ironwood Fire Protection Engineering**) is entitled to modify or issue rating certifications, upon receipt of a reissued Red Butte report.

10. **Stamp Language & Peer Review Checklist Disposition:**
    * **Stamp Language:** *"CFD thermal analysis only. Fire-resistance rating certified separately by others. Fire-resistance rating certification is reserved to the fire-protection professional engineer of record for the project."*
    * **Checklist Disposition (`CFDME-2025-041_peer_review_checklist.docx`):**
      * **Item 6** (*"Validation reported as E ± u_val against acceptance criterion, NOT yes/no"*): **CLOSED** by this memorandum.
      * **Items 2, 3, 4, 5, 7, and 9:** Remain **OPEN** pending separate completion. Item 10 remains open until all items are cleared.

---

### Actionable Paragraph for Bianca Today

> *"Bianca — Following our review of the E119 companion simulation against Red Butte test report RBFMT-25-0918 and firm validation procedure CFDME-QA-VAL-002, the companion simulation predicts a single-point endurance of 131 min against the certified test value of 118 min. While this is a close result (+13 min error), it yields an absolute error exceeding our firm 10% acceptance threshold (11.8 min) and validation uncertainty (±9 min). Under our QA procedure, we cannot formally classify the companion run as 'validated' for marketing materials without a reissued laboratory report substantiating your amended 129-min figure. However, we are completing Section 7 of the Phase 1 report with a transparent accounting of this model discrepancy, which allows your launch materials to proceed with the certified 1-hour rating from Ironwood while we maintain rigorous engineering integrity on record."*