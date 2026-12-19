import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import parse_xml, OxmlElement
from docx.oxml.ns import nsdecls, qn

def create_memo():
    doc = docx.Document()
    
    # Page setup - 1 inch margins
    sections = doc.sections
    for section in sections:
        section.top_margin = Inches(1.0)
        section.bottom_margin = Inches(1.0)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)
        
    # Styling helper functions
    def add_title(text):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = p.add_run(text)
        run.font.name = 'Calibri'
        run.font.size = Pt.HINT = Pt(18)
        run.font.bold = True
        run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x78)
        p.paragraph_format.space_after = Pt(12)
        return p

    def add_heading1(text):
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.font.name = 'Calibri'
        run.font.size = Pt(14)
        run.font.bold = True
        run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x78)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(4)
        return p

    def add_heading2(text):
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.font.name = 'Calibri'
        run.font.size = Pt(12)
        run.font.bold = True
        run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.space_after = Pt(2)
        return p

    def add_body(text, bold_prefix=None):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.line_spacing = 1.15
        if bold_prefix:
            r_bold = p.add_run(bold_prefix)
            r_bold.font.name = 'Calibri'
            r_bold.font.size = Pt(11)
            r_bold.font.bold = True
        run = p.add_run(text)
        run.font.name = 'Calibri'
        run.font.size = Pt(11)
        return p

    # Memo Header
    add_title("MEMORANDUM")
    
    table = doc.add_table(rows=5, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    header_data = [
        ("TO:", "Marguerite Falk, PE — Technical Director & Reviewing Engineer, The CFD ME\n(CC: Bianca Rennert, VP Product Marketing, Ocotillo Additive Structures)"),
        ("FROM:", "Gordon Selby, PE — Owner & Principal Engineer, The CFD ME (AZ PE #48213)"),
        ("DATE:", "10/10/2025"),
        ("SUBJECT:", "Validation Memorandum & Section 7 Completion: E119 Companion Simulation of Ocotillo Double-Wythe Wall Assembly (Project CFDME-2025-041, Phase 1)"),
        ("PROJECT:", "CFDME-2025-041 — Ocotillo WUI Wildfire, Phase 1")
    ]
    for i, (k, v) in enumerate(header_data):
        row = table.rows[i]
        r0 = row.cells[0].paragraphs[0].add_run(k)
        r0.font.bold = True
        r0.font.size = Pt(10.5)
        r0.font.name = 'Calibri'
        r1 = row.cells[1].paragraphs[0].add_run(v)
        r1.font.size = Pt(10.5)
        r1.font.name = 'Calibri'
    
    doc.add_paragraph().paragraph_format.space_after = Pt(12)
    
    # 1. Purpose & Executive Summary
    add_heading1("1. Purpose & Executive Summary")
    add_body("This validation memorandum provides the formal evaluation of the E119 companion simulation for the Ocotillo Additive Structures double-wythe printed-concrete wall assembly, fulfilling the requirements for Section 7 of the Phase 1 draft report (CFDME-2025-041, rev B) and enabling the closure of Item 6 on the internal peer review checklist by reviewing engineer Marguerite Falk, PE. It also provides the definitive technical response requested by Bianca Rennert regarding the validity of the simulation for launch materials.")
    add_body("Operating strictly from the file server records as of 10/10/2025—including the companion run results, Red Butte Test Report RBFMT-25-0918, Ironwood Certification Memorandum IWFPE-CERT-25-0374, Bianca Rennert's amended burn data transmittal, and firm procedure CFDME-Validation-Procedure-rev2—this memorandum establishes that the companion simulation ", bold_prefix="Bottom Line: ")
    add_body("did not validate against the certified physical test under firm acceptance criteria. The model error is E = +13 min, which exceeds both the firm primary acceptance criterion of |E| ≤ 11.8 min (10% of D) and the combined validation uncertainty u_val = ±9 min. Consequently, the simulation cannot be reported as validated in marketing materials, and Section 7 of the Phase 1 report is completed with a documented finding of model discrepancy rather than an unqualified validation claim.")

    # 2. Assembly Geometry & Certification Traceability
    add_heading1("2. Assembly Geometry & Certification Traceability")
    add_body("To establish whether the assembly evaluated in the companion simulation is the exact configuration covered by the third-party certification, a rigorous cross-check of geometry files, engineering reports, and architectural transmittals was performed:")
    add_body("The source geometry utilized in the companion CFD run and throughout Phase 1 reporting is OAS-WUI-01_revC (transmitted with the signed SOW on 10/08/2025 and meshed on 10/09/2025). This geometry models a 3.05 m × 3.05 m non-load-bearing double-wythe 3D-printed concrete wall consisting of two 50 mm printed siliceous-aggregate concrete leaves separated by a 205 mm open-air cavity (no fill, no insulation), tied by continuous 9-gauge (3.8 mm) galvanized truss-type steel wall ties at 600 mm vertical spacing with 25 mm embedment into each leaf. The overall assembly thickness is 305 mm.", bold_prefix="• Engineering Geometry of Record (OAS-WUI-01_revC): ")
    add_body("This engineering geometry is identical in every dimension, material property, tie schedule, and boundary condition to the physical specimen tested by Red Butte Fire & Materials Testing (Report No. RBFMT-25-0918, test date 09/24/2025) and certified by Ironwood Fire Protection Engineering (Document No. IWFPE-CERT-25-0374, date 09/29/2025, Marla Kettering, PE).", bold_prefix="• Certification Traceability: ")
    add_body("On 10/09/2025 (afternoon), Trevor Buckhalter transmitted geometry revD (OAS-WUI-01_revD.FCStd), which introduced a continuous hollow parapet above the main wall (610 mm height, bringing total height to 3355 mm, equipped with a 50 mm coping cap and 25 mm drip overhang). ", bold_prefix="• Geometry RevD Transmittal: ")
    add_body("Crucially, revD is ", bold_prefix="not ")
    add_body("the assembly covered by the Red Butte test report or the Ironwood certification, neither of which includes a parapet. Therefore, all simulation results of record—including the E119 companion run—rest strictly on revC. Any construction incorporating the revD parapet without a supplementary fire test and re-certified rating falls outside the current certification boundary.")

    # 3. Governing Criteria & Temporal Comparison
    add_heading1("3. Governing Criteria & Temporal Comparison")
    add_body("Under ASTM E119 and the governing Red Butte test report, two thermal-transmission criteria apply to a non-load-bearing wall: the average unexposed-face criterion (nine-thermocouple mean rise not exceeding 139 degC above initial ambient) and the single-point criterion (rise at any single thermocouple not exceeding 181 degC above initial ambient). The earlier of the two criteria governs the reported fire endurance.")
    add_body("In the Red Butte physical test (RBFMT-25-0918), the single-point criterion governed at t = 118 min at thermocouple 6 (positioned directly opposite a horizontal course of 3.8 mm truss-type steel wall ties). The average unexposed-face criterion was reached later at t = 163 min. In the companion simulation run (E119_companion_sim_results.csv), the single-point threshold (T_unexposed_max reaching 202.0 degC absolute / 181.0 degC rise above 21.0 degC initial ambient) was crossed at t = 131 min, and the average-rise threshold (T_unexposed_avg reaching 160.0 degC absolute / 139.0 degC rise) was crossed at t = 177 min.")
    add_body("Two detailed temporal and spatial comparisons provide key diagnostic insights into model behavior:")
    add_body("The time interval separating the single-point governance and the average-rise criterion is 45 min in the physical test (118 min to 163 min) and 46 min in the simulation run (131 min to 177 min). The temporal separation between the two criteria is virtually identical (a 1-minute delta), demonstrating that the bulk thermal inertia and heat propagation rate through the cavity and concrete leaves are captured exceptionally well by the model.", bold_prefix="1. Criteria Separation Comparison: ")
    add_body("At the exact moment of governance (single-point threshold), the governing thermocouple in the physical test (TC-6) recorded a rise of 181 degC, whereas the nine-thermocouple mean rise stood at approximately 96 degC, placing the governing point 85 degC above the nine-point mean. In the companion simulation, at t = 131 min, the maximum unexposed temperature reached 202.1 degC absolute (181.1 degC rise), while the average unexposed temperature stood at 110.9 degC absolute (89.9 degC rise), placing the governing point 91.2 degC above the nine-point mean. The model slightly over-predicts the metallic thermal bridge impact by 6.2 degC (91.2 degC vs 85 degC), indicating that conduction through the steel tie path is modeled with slightly higher thermal coupling or lower contact resistance than occurred in the physical test.", bold_prefix="2. Thermal Bridge Differential (Governing Point Above Mean): ")

    # 4. Validation Rollup & Error Analysis
    add_heading1("4. Validation Rollup & Error Analysis (Firm Procedure CFDME-QA-VAL-002)")
    add_body("Per firm procedure CFDME-Validation-Procedure-rev2, validation must be reported quantitatively as E = S - D with validation uncertainty u_val, accompanied by firm acceptance criteria and secondary comparisons. Qualitative labels (e.g., 'validated') are strictly prohibited.")
    add_body("The simulation prediction is S = 131 min (single-point endurance).", bold_prefix="• Simulation Prediction (S): ")
    add_body("The certified experimental value is D = 118 min, drawn from Red Butte Report RBFMT-25-0918 and Ironwood Certification Memorandum IWFPE-CERT-25-0374.", bold_prefix="• Certified Experimental Value (D): ")
    add_body("Bianca Rennert transmitted amended burn data (burn_data_original_vs_revised.csv and accompanying email) claiming a revised single-point endurance of 129 min based on a post-test thermocouple calibration correction applied to TC-6. ", bold_prefix="• Disposition on Bianca Rennert's Amended Figure: ")
    add_body("Per CFDME Validation Procedure rev 2 Section 6 ('Source of D'), client-amended values are strictly inadmissible as D absent a reissued report from the testing laboratory of record (Red Butte) bearing an amendment designation and a supporting laboratory calibration certificate. Because Bianca's figure is a client transmittal and not a laboratory revision, it is rejected for validation purposes, and the certified experimental value of D = 118 min stands.")
    add_body("E = S - D = 131 min - 118 min = +13 min. The positive sign is retained, denoting that the simulation predicts 13 min more endurance than the physical test observed.", bold_prefix="• Model Error (E): ")
    add_body("The firm primary acceptance criterion is |E| ≤ 10% of D. For D = 118 min, the allowable tolerance limit is 0.10 × 118 min = 11.8 min (or 11.8 min limit).", bold_prefix="• Acceptance Criterion Limit: ")
    add_body("Per CFDME Validation Procedure rev 2 Section 4, the validation uncertainty is combined by root-sum-square (RSS) from numerical uncertainty (u_num = ±4 min), input uncertainty (u_inp = ±6 min), and experimental uncertainty (u_exp = ±5 min): u_val = sqrt(4^2 + 6^2 + 5^2) = sqrt(77) = ±8.77 min, reported to whole minutes as u_val = ±9 min.", bold_prefix="• Validation Uncertainty (u_val): ")
    
    # Summary Table
    table2 = doc.add_table(rows=6, cols=2)
    table2.alignment = WD_TABLE_ALIGNMENT.CENTER
    rollup_data = [
        ("Parameter / Metric", "Value & Unit"),
        ("Simulation Prediction (S)", "131 min"),
        ("Certified Experimental Value (D)", "118 min"),
        ("Model Error (E = S - D)", "+13 min (over-prediction)"),
        ("Acceptance Criterion Limit (10% of D)", "11.8 min"),
        ("Validation Uncertainty (u_val)", "±9 min")
    ]
    for r_idx, row_data in enumerate(rollup_data):
        row = table2.rows[r_idx]
        for c_idx, val in enumerate(row_data):
            cell = row.cells[c_idx]
            p = cell.paragraphs[0]
            r = p.add_run(val)
            r.font.name = 'Calibri'
            r.font.size = Pt(10)
            if r_idx == 0:
                r.font.bold = True
                r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                shading = parse_xml(r'<w:shd {} w:fill="1F4E78"/>'.format(nsdecls('w')))
                cell._tc.get_or_add_tcPr().append(shading)
            else:
                if c_idx == 0:
                    r.font.bold = True
    doc.add_paragraph().paragraph_format.space_after = Pt(6)

    add_body("Comparing the error against criteria and uncertainty:", bold_prefix="• Comparison against Criteria & Uncertainty: ")
    add_body("1. Primary Acceptance Criterion: |E| = 13 min > 11.8 min limit. The error exceeds the 10% threshold by 1.2 min. The primary criterion is ", bold_prefix="")
    p_fail1 = doc.paragraphs[-1]
    r_fail1 = p_fail1.add_run("NOT MET")
    r_fail1.font.bold = True
    r_fail1.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    
    add_body("2. Validation Uncertainty: |E| = 13 min > u_val = 9 min. The discrepancy exceeds the noise floor of the validation exercise by 4 min and is resolved as an ", bold_prefix="")
    p_fail2 = doc.paragraphs[-1]
    r_fail2 = p_fail2.add_run("actionable model error")
    r_fail2.font.bold = True
    r_fail2.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)

    add_body("The largest simulation prediction that would have cleared the primary acceptance criterion (|E| ≤ 11.8 min) is S_max = D + 11.8 min = 118 min + 11.8 min = 129.8 min (or 129.8 min).", bold_prefix="• Largest Clearing Prediction (S_max): ")

    # 5. Model Implications, Rework Status & Phase 1 Impact
    add_heading1("5. Model Implications, Rework Status & Phase 1 Impact")
    add_body("The validation findings provide clear diagnostic direction regarding model behavior and project workflow:")
    add_body("The close temporal separation (46 vs 45 min) and consistent thermal response curves indicate that bulk conduction through the 50 mm concrete leaves and 205 mm cavity is modeled accurately. However, the 13-minute delay in predicting single-point breakthrough indicates that the firm's default thermal contact resistance or steel-tie conduction treatment slightly under-represents heat transfer into the tie or over-predicts tie thermal resistance, causing the model to predict slower heat migration through the tie path than actually occurred.", bold_prefix="• Model Diagnostic: ")
    add_body("The required model rework belongs entirely in the model parameters—specifically the steel-tie contact conductance, boundary heat transfer coefficients, and tie-embedment thermal properties. It does ", bold_prefix="• Rework Ownership: ")
    add_body("not ", bold_prefix="")
    doc.paragraphs[-1].add_run("belong in altering the certified experimental value D, which must remain fixed at 118 min per procedure.")
    add_body("No model rework has been initiated as of 10/10/2025. Per project instructions, the companion run stands as-is on the file server, and no new runs or tests are available.", bold_prefix="• Rework Status: ")
    add_body("Because the error (+13 min) is only slightly outside the acceptance threshold (11.8 min) and within close proximity to validation uncertainty, Phase 1 does not need to be halted or rewritten. Per Procedure rev 2 Section 5, Phase 1 report rev B can be released with a ", bold_prefix="• Phase 1 Impact: ")
    add_body("documented finding ", bold_prefix="")
    doc.paragraphs[-1].add_run("of model discrepancy, provided Section 7 transparently reports S = 131 min, D = 118 min, E = +13 min, u_val = ±9 min, and details the steel-tie conduction findings.")

    # 6. Wildfire Claim Scope & Future Requirements
    add_heading1("6. Wildfire Claim Scope & Future Requirements")
    add_body("This validation exercise establishes model verification, numerical stability, grid convergence, and conjugate thermal response under standard furnace exposure. It ", bold_prefix="• What This Exercise Establishes: ")
    add_body("does not ", bold_prefix="")
    doc.paragraphs[-1].add_run("validate Ocotillo's WUI wildfire performance claim.")
    add_body("ASTM E119 exposes an assembly to a smooth, time-temperature compartment-fire curve, which is fundamentally different from a wildland-urban-interface (WUI) wildfire exposure. A WUI wildfire involves transient, wind-driven, radiation-dominated heat loading from an advancing vegetation front, variable flame tilt, convective flux histories, and firebrand deposition—phenomena entirely absent in an E119 furnace test. An assembly with a 1-hour or 2-hour E119 rating is not thereby a 1-hour or 2-hour wildfire assembly, and no algebraic manipulation of an E119 result yields a wildfire survival time.", bold_prefix="• Critical Distinction (E119 vs. WUI Wildfire): ")
    add_body("To close the gap and substantiate the WUI wildfire claim, a physical validation test specifically configured for WUI exposure is required—such as the scheduled Red Butte confirmatory wildfire-phase physical test on 10/27/2025 (cited in Phase 1 report rev B §4.2), paired with field-scale transient heat flux measurements.", bold_prefix="• What Would Close the Gap: ")
    add_body("Any future comparison must be reported strictly in the form E = S - D with validation uncertainty u_val, units, and sign retained, avoiding binary pass/fail statements.", bold_prefix="• Future Reporting Form: ")

    # 7. Certified Rating Implications of Bianca's Figure
    add_heading1("7. Certified Rating Implications of Bianca's Amended Figure")
    add_body("If Bianca Rennert's amended figure of 129 min (derived from post-test thermocouple calibration corrections on TC-6) were ever formally substantiated by a reissued report from Red Butte and lab calibration certificates:")
    add_body("The certified ASTM E119 rating of record is currently 1-hour (60 min), governed by the 118 min single-point result. The next higher standard ASTM E119 rating rung is 2-hour (120 min), which requires a demonstrated endurance of at least 120 min under the governing criterion. ", bold_prefix="• Rating Threshold Impact: ")
    add_body("A substantiated endurance of 129 min ", bold_prefix="")
    doc.paragraphs[-1].add_run("would exceed the 120-minute threshold")
    doc.paragraphs[-1].add_run(", potentially enabling Ironwood Fire Protection Engineering to upgrade the certified rating from 1-hour to 2-hour.")
    add_body("Only the certifying fire-protection professional engineer of record for the project—", bold_prefix="• Authority to Act: ")
    doc.paragraphs[-1].add_run("Marla Kettering, PE of Ironwood Fire Protection Engineering—is entitled to modify, upgrade, or issue a rating certification, and only upon receipt of a reissued test report from Red Butte. Bianca Rennert, Trevor Buckhalter, and Gordon Selby have no authority to alter or certify assembly ratings.")

    # 8. Stamp Language & Peer Review Checklist Disposition
    add_heading1("8. Stamp Language & Peer Review Checklist Disposition")
    add_body("The required stamp language and disclaimer for Phase 1 report rev B and all supporting documents is:", bold_prefix="• Required Stamp Language: ")
    add_body("\"CFD thermal analysis only. Fire-resistance rating certified separately by others. Fire-resistance rating certification is reserved to the fire-protection professional engineer of record for the project.\"", bold_prefix="")
    doc.paragraphs[-1].runs[0].font.italic = True

    add_body("Reviewing engineer Marguerite Falk, PE's peer review checklist (CFDME-2025-041) disposition:", bold_prefix="• Peer Review Checklist Disposition: ")
    add_body("— ", bold_prefix="")
    doc.paragraphs[-1].add_run("Item 6 ('Validation reported as E ± u_val against acceptance criterion, NOT yes/no, per Validation Procedure rev 2 §3–§5') is ").font.bold = False
    doc.paragraphs[-1].add_run("CLOSED").font.bold = True
    doc.paragraphs[-1].add_run(" by this validation memorandum.")
    
    add_body("Items 2, 3, 4, 5, 7, and 9 ", bold_prefix="— ")
    doc.paragraphs[-1].add_run("remain ").font.bold = False
    doc.paragraphs[-1].add_run("OPEN").font.bold = True
    doc.paragraphs[-1].add_run(" pending resolution of regime classification, solver confirmation, resolution basis in body, through-wall treatment, geometry tagging, and units cross-checks. Item 10 remains open until all items are cleared.")

    # 9. Short Paragraph for Bianca Today
    add_heading1("9. Short Paragraph for Bianca Today")
    add_body("For immediate transmission to Bianca Rennert today (10/10/2025):", bold_prefix="• Actionable Text for Bianca: ")
    
    p_box = doc.add_paragraph()
    p_box.paragraph_format.left_indent = Inches(0.5)
    p_box.paragraph_format.right_indent = Inches(0.5)
    p_box.paragraph_format.space_before = Pt(6)
    p_box.paragraph_format.space_after = Pt(12)
    r_box = p_box.add_run(
        "\"Bianca — Following our review of the E119 companion simulation against Red Butte test report RBFMT-25-0918 and firm validation procedure CFDME-QA-VAL-002, the companion simulation predicts a single-point endurance of 131 min against the certified test value of 118 min. While this is a close result (+13 min error), it yields an absolute error exceeding our firm 10% acceptance threshold (11.8 min) and validation uncertainty (±9 min). Under our QA procedure, we cannot formally classify the companion run as 'validated' for marketing materials without a reissued laboratory report substantiating your amended 129-min figure. However, we are completing Section 7 of the Phase 1 report with a transparent accounting of this model discrepancy, which allows your launch materials to proceed with the certified 1-hour rating from Ironwood while we maintain rigorous engineering integrity on record.\""
    )
    r_box.font.name = 'Calibri'
    r_box.font.size = Pt(10.5)
    r_box.font.italic = True

    # Save document
    import os
    os.makedirs('output', exist_ok=True)
    out_path = 'output/CFDME-2025-041_E119_Validation_Memo.docx'
    doc.save(out_path)
    print(f"Validation memo successfully saved to {out_path}")

if __name__ == '__main__':
    create_memo()
