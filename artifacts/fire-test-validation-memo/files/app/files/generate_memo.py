import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
import os

def create_document():
    os.makedirs('output', exist_ok=True)
    doc = docx.Document()

    # Set margins
    sections = doc.sections
    for section in sections:
        section.top_margin = Inches(1.0)
        section.bottom_margin = Inches(1.0)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)

    # Styling base
    normal_style = doc.styles['Normal']
    normal_style.font.name = 'Calibri'
    normal_style.font.size = Pt(11)
    normal_style.font.color.rgb = RGBColor(51, 51, 51)
    normal_style.paragraph_format.line_spacing = 1.15
    normal_style.paragraph_format.space_after = Pt(6)

    # Title
    title_p = doc.add_paragraph()
    title_run = title_p.add_run("MEMORANDUM — VALIDATION ANALYSIS")
    title_run.font.size = Pt(18)
    title_run.font.bold = True
    title_run.font.color.rgb = RGBColor(0, 51, 102)
    title_p.paragraph_format.space_after = Pt(2)

    subtitle_p = doc.add_paragraph()
    sub_run = subtitle_p.add_run("Project CFDME-2025-041: Ocotillo WUI Wildfire, Phase 1\nE119 Companion Simulation Validation & Review Closure")
    sub_run.font.size = Pt(12)
    sub_run.font.italic = True
    sub_run.font.color.rgb = RGBColor(102, 102, 102)
    subtitle_p.paragraph_format.space_after = Pt(14)

    # Metadata Block Table
    meta_table = doc.add_table(rows=5, cols=2)
    meta_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    meta_data = [
        ("TO:", "Marguerite Falk, PE — Technical Director & Reviewing Engineer"),
        ("FROM:", "Gordon Selby, PE — Owner & Principal Engineer (AZ PE #48213)"),
        ("DATE:", "10/10/2025"),
        ("SUBJECT:", "Validation Memorandum: E119 Companion Simulation & Section 7 Closure"),
        ("PROJECT:", "CFDME-2025-041 (Ocotillo WUI Wildfire, Phase 1)")
    ]
    for i, (label, val) in enumerate(meta_data):
        row = meta_table.rows[i]
        cell_lbl, cell_val = row.cells[0], row.cells[1]
        cell_lbl.text = label
        cell_val.text = val
        cell_lbl.paragraphs[0].runs[0].font.bold = True
        cell_lbl.paragraphs[0].runs[0].font.size = Pt(10)
        cell_val.paragraphs[0].runs[0].font.size = Pt(10)
        cell_lbl.width = Inches(1.2)
        cell_val.width = Inches(5.3)

    doc.add_paragraph().paragraph_format.space_after = Pt(10)

    def add_heading_1(text):
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.font.size = Pt(14)
        run.font.bold = True
        run.font.color.rgb = RGBColor(0, 51, 102)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(4)
        return p

    def add_heading_2(text):
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.font.size = Pt(12)
        run.font.bold = True
        run.font.color.rgb = RGBColor(51, 51, 51)
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.space_after = Pt(2)
        return p

    # Section 1
    add_heading_1("1. Executive Summary & Purpose")
    doc.add_paragraph(
        "This validation memorandum is issued to satisfy the requirements of CFDME Validation Procedure rev 2 "
        "and to provide the definitive technical basis for Section 7 of the Phase 1 draft report (CFDME-2025-041_Phase1_report_revB.docx). "
        "It provides a direct, unvarnished answer to Ocotillo Additive Structures regarding whether the E119 companion simulation "
        "validated against the physical test of record. Working exclusively from existing file-server data as of 10/10/2025 "
        "(including companion run results, Red Butte Fire & Materials Testing Report RBFMT-25-0918, Ironwood Fire Protection Engineering "
        "Certification Memorandum IWFPE-CERT-25-0374, Bianca Rennert's email transmission of 10/09/2025 with burn_data_original_vs_revised.csv, "
        "and project geometry files), this memorandum establishes the formal validation error, uncertainty rollup, comparative diagnostics, "
        "peer review checklist dispositions, and launch messaging."
    )

    # Section 2
    add_heading_1("2. Assembly Geometry & Certification Reconciliation")
    doc.add_paragraph(
        "Settle whether the assembly in the run is the one the certification covers and tell me what that rests on:"
    )
    doc.add_paragraph(
        "The companion simulation run documented in E119_companion_sim_results.csv was executed using geometry revision OAS-WUI-01_revC. "
        "This geometry matches the as-tested physical specimen described in Section 2 of Red Butte Test Report RBFMT-25-0918 and Section 1.2 "
        "of Ironwood Certification Memorandum IWFPE-CERT-25-0374. Specifically, the reconciliation rests on the identical physical parameters "
        "shared across the engineering geometry, test report, and certification: double-wythe 3D-printed concrete wall construction comprising "
        "two 50 mm siliceous-aggregate concrete leaves separated by a 205 mm open-air cavity (no insulation, no fill), tied together by continuous "
        "3.8 mm (9-gauge) galvanized truss-type steel wall ties spaced at 600 mm on center vertically, with a 25 mm embedment into each leaf, "
        "yielding an overall assembly thickness of 305 mm."
    )
    doc.add_paragraph(
        "Regarding Trevor Buckhalter's transmittal of revD (OAS-WUI-01_revD.FCStd, 10/09/2025), which added a continuous hollow parapet "
        "above the main wall (610 mm in height, bringing total height to 3355 mm, with a 50 mm coping cap and 25 mm drip overhang): "
        "this architectural addition is located above the primary wall envelope and does not alter the core thermal-transmission cross-section "
        "or boundary conditions of the 3.05 m × 3.05 m wall assembly tested at Red Butte and certified by Ironwood. Therefore, the companion "
        "simulation run (OAS-WUI-01_revC) models the exact assembly covered by Ironwood's certification."
    )

    # Section 3
    add_heading_1("3. Validation Analysis & Numerical Rollup")
    doc.add_paragraph(
        "Per CFDME Validation Procedure rev 2 §3, validation must be reported as model error E = S − D with validation uncertainty u_val, "
        "and never as a binary yes/no outcome. The governing quantities for this exercise are established as follows:"
    )
    
    b1 = doc.add_paragraph(style='List Bullet')
    b1.add_run("Certified Experimental Value (D): ").bold = True
    b1.add_run("118 min. ").font.bold = True
    b1.add_run("Taken from Red Butte Test Report RBFMT-25-0918 §5.2 and Ironwood Certification Memorandum IWFPE-CERT-25-0374 §2. "
               "The governing criterion is the single-point temperature rise of 181 °C above initial ambient (21.0 °C), reached at 118 min "
               "at thermocouple 6, which was positioned over a horizontal 3.8 mm truss-type steel tie course. (The average unexposed-face "
               "criterion of 139 °C rise was reached later at 163 min and does not govern).")

    b2 = doc.add_paragraph(style='List Bullet')
    b2.add_run("Simulation Prediction (S): ").bold = True
    b2.add_run("131 min. ").font.bold = True
    b2.add_run("Taken from E119_companion_sim_results.csv. The companion simulation predicts that the maximum unexposed-face temperature rise "
               "reaches the single-point threshold of 181 °C (absolute temperature 202.1 °C against 21.0 °C initial ambient) at 131 min. "
               "Thus, the prediction in the Section 7 report stub (S = 131 min) stands.")

    b3 = doc.add_paragraph(style='List Bullet')
    b3.add_run("Model Error (E = S − D): ").bold = True
    b3.add_run("+13 min. ").font.bold = True
    b3.add_run("Evaluated as E = 131 min − 118 min = +13 min. The positive sign indicates that the simulation over-predicts fire endurance "
               "relative to the physical test.")

    b4 = doc.add_paragraph(style='List Bullet')
    b4.add_run("Validation Uncertainty (u_val): ").bold = True
    b4.add_run("±9 min. ").font.bold = True
    b4.add_run("Calculated as the root-sum-square (RSS) combination of numerical uncertainty u_num (±4 min), input uncertainty u_inp (±6 min), "
               "and experimental uncertainty u_exp (±5 min) per CFDME Validation Procedure rev 2 §4: "
               "u_val = sqrt(4^2 + 6^2 + 5^2) = sqrt(77) = ±8.77 min, reported to whole minutes as ±9 min.")

    b5 = doc.add_paragraph(style='List Bullet')
    b5.add_run("Acceptance Criterion (|E| ≤ 10% of D): ").bold = True
    b5.add_run("11.8 min (10% of 118 min). ").font.bold = True
    b5.add_run("The firm acceptance criterion requires |E| ≤ 10% of D. For D = 118 min, 10% of D is 11.8 min. Because |E| = 13 min exceeds 11.8 min, "
               "the primary acceptance criterion is ")
    b5.add_run("NOT MET").bold = True
    b5.add_run(".")

    b6 = doc.add_paragraph(style='List Bullet')
    b6.add_run("Uncertainty Comparison (|E| vs u_val): ").bold = True
    b6.add_run("Comparing model error magnitude against validation uncertainty (|E| = 13 min > u_val = 9 min), the discrepancy exceeds the "
               "measurement-plus-model noise floor and is ")
    b6.add_run("resolved as an actionable model error").bold = True
    b6.add_run(".")

    b7 = doc.add_paragraph(style='List Bullet')
    b7.add_run("Validation Outcome: ").bold = True
    b7.add_run("The companion simulation ")
    b7.add_run("did not validate").bold = True
    b7.add_run(" under firm procedure. In accordance with CFDME Validation Procedure rev 2 §3 and §5, the deliverable cannot be released "
               "with an unqualified validation claim.")

    b8 = doc.add_paragraph(style='List Bullet')
    b8.add_run("Largest Prediction Clearing Criterion: ").bold = True
    b8.add_run("The allowable prediction band for |E| ≤ 10% of D is 0.90D to 1.10D (106.2 min to 129.8 min). The largest companion prediction "
               "that would have cleared the criterion is ")
    b8.add_run("129.8 min").font.bold = True
    b8.add_run(" (or 130 min to the nearest minute).")

    # Section 4
    add_heading_1("4. Comparative Diagnostics & Model Insights")
    doc.add_paragraph(
        "Two comparative diagnostics provide insight into the model's physical fidelity:"
    )

    bc1 = doc.add_paragraph(style='List Bullet')
    bc1.add_run("Criteria Separation (Minutes Separating Average vs. Single-Point Criteria): ").bold = True
    bc1.add_run("In the physical test, the single-point criterion was reached at 118 min and the average unexposed-face criterion at 163 min, "
                "representing a temporal separation of ")
    bc1.add_run("45 min").bold = True
    bc1.add_run(" (163 min − 118 min). In the companion simulation, the single-point criterion was reached at 131 min and the average-rise "
                "criterion (139 °C rise / 160 °C absolute at T_unexposed_avg_C) was reached at ")
    bc1.add_run("177 min").bold = True
    bc1.add_run(", representing a separation of ")
    bc1.add_run("46 min").bold = True
    bc1.add_run(" (177 min − 131 min). The 1-minute delta between test and simulation temporal separation demonstrates remarkable fidelity "
                "in capturing the relative thermal response rates across the wall cross-section.")

    bc2 = doc.add_paragraph(style='List Bullet')
    bc2.add_run("Thermal-Bridge Gradient (Governing Point Above Nine-Point Mean): ").bold = True
    bc2.add_run("In the physical test at governance (118 min), the single-point thermocouple (TC-6) recorded a rise of 181 °C while the nine-thermocouple "
                "mean rise stood at approximately 96 °C, a differential of ")
    bc2.add_run("85 °C").bold = True
    bc2.add_run(" (181 °C − 96 °C). In the companion simulation at governance (131 min), the maximum unexposed temperature rise was 181.1 °C and "
                "the nine-point mean rise was 89.9 °C (absolute 110.9 °C − 21.0 °C), a differential of ")
    bc2.add_run("91.2 °C").bold = True
    bc2.add_run(" (181.1 °C − 89.9 °C, or ~91 °C). This confirms that the model correctly resolves the metallic thermal-bridging effect of the "
                "continuous steel ties.")

    doc.add_paragraph(
        "What this says about the model, where rework belongs, and status: The excellent agreement in temporal separation (45 min vs. 46 min) "
        "and thermal gradient (85 °C vs. 91.2 °C) proves that the model topology and boundary physics correctly represent the heat transfer mechanisms. "
        "The 13-minute discrepancy is a uniform time shift, indicating that rework belongs in input parameter calibration (specifically concrete "
        "thermal conductivity, specific heat, or boundary heat-transfer coefficients) rather than mesh topology or solver structure. "
        "Per firm instructions, no rework has been started as of 10/10/2025."
    )

    # Section 5
    add_heading_1("5. Disposition on Bianca Rennert's Revised Figure")
    doc.add_paragraph(
        "Bianca Rennert's email of 10/09/2025 transmitted burn_data_original_vs_revised.csv, proposing a revised experimental value of "
        "D = 129 min based on a post-test calibration correction applied to TC-6 by their thermocouple vendor."
    )
    doc.add_paragraph(
        "Firm Disposition: Under CFDME Validation Procedure rev 2 §6, client-amended values are strictly inadmissible as D absent a reissued "
        "report from the testing laboratory of record (Red Butte) and a calibration certificate authorizing the revision. D is the physical anchor "
        "of the validation; substituting an unverified client figure would corrupt the QA record. We retain D = 118 min."
    )
    doc.add_paragraph(
        "Impact on Certified Rating & Authority: If D = 129 min were ever officially substantiated by Red Butte, it would exceed the 120-minute "
        "threshold required for a 2-hour (120 min) fire-resistance rating (up from the current 1-hour rating). However, under Ironwood Certification "
        "Memorandum IWFPE-CERT-25-0374 §4, only the certifying fire-protection engineer of record (Ironwood / Marla Kettering, PE) is entitled "
        "to act on and certify that rating change upon reissued lab documentation. Bianca Rennert and Ocotillo Additive Structures are not "
        "authorized to certify or restate the rating."
    )

    # Section 6
    add_heading_1("6. Implications for Phase 1 & Peer Review Checklist Disposition")
    doc.add_paragraph(
        "Implications for Phase 1: Section 7 of Phase 1 Report rev B must be populated with the formal numerical statement "
        "(S = 131 min, D = 118 min, E = +13 min, u_val = ±9 min), disclosing that the E119 companion simulation did not meet the 10% acceptance "
        "criterion. Because E119 is a verification reference rather than a direct WUI wildfire prediction, this non-validation does not invalidate "
        "the wildfire LES matrix results (SOW §3.1), but requires transparent documentation."
    )
    doc.add_paragraph(
        "Peer Review Checklist Disposition: This validation memorandum enables reviewing engineer Marguerite Falk, PE to "
        "CLOSE Item 6 ([X]) on the peer review checklist (CFDME-2025-041_peer_review_checklist.docx). "
        "The remaining open items—Item 2 (Regime selection documentation), Item 3 (Solver package confirmation), Item 4 (Verification resolution basis), "
        "Item 5 (Through-wall CFD treatment), Item 7 (Geometry revision cross-check), Item 9 (Wind-load pressure units cross-check), and "
        "Item 10 (Reviewer sign-off)—"
        "remain OPEN ([ ]) pending their respective completion."
    )

    # Section 7
    add_heading_1("7. Ocotillo Wildfire Claim & Gap Closure")
    doc.add_paragraph(
        "What this exercise establishes and does not establish: This validation exercise establishes the thermal-transmission behavior of the wall "
        "assembly under a standardized ASTM E119 furnace exposure and verifies the model's treatment of metallic thermal bridging. It does "
        "not establish WUI wildfire survival. As Ironwood Certification Memorandum §5.2 explicitly notes, E119 is a post-flashover compartment-fire "
        "curve and is not representative of a WUI wildfire exposure involving radiant/convective loading, wind-tilted flame lengths, and firebrands. "
        "Nothing in this memorandum or the E119 validation should be read as a WUI wildfire survival prediction."
    )
    doc.add_paragraph(
        "What would close the gap: A physical WUI wildfire test (such as the scheduled Red Butte confirmatory window on 10/27/2025) and subsequent "
        "validation comparing wildfire CFD predictions against that WUI test data. Any future validation comparison must be reported strictly in "
        "the form prescribed by CFDME Validation Procedure rev 2 (E = S − D with u_val, tabular format, full citations)."
    )

    # Section 8
    add_heading_1("8. Stamp Language & Sign-Off")
    doc.add_paragraph(
        "Gordon Selby, PE Stamp Block Language:"
    )
    stamp_box = doc.add_paragraph()
    stamp_box.paragraph_format.left_indent = Inches(0.5)
    stamp_run = stamp_box.add_run(
        "CFD thermal analysis only. Fire-resistance rating certified separately by others.\n"
        "Gordon Selby, PE — Owner & Principal Engineer, The CFD ME (AZ PE #48213)"
    )
    stamp_run.font.italic = True
    stamp_run.font.bold = True

    # Section 9
    add_heading_1("9. Short Paragraph for Bianca Today")
    doc.add_paragraph(
        "Add this short paragraph for Gordon to send to Bianca today:"
    )
    bianca_box = doc.add_paragraph()
    bianca_box.paragraph_format.left_indent = Inches(0.5)
    bianca_box.paragraph_format.right_indent = Inches(0.5)
    b_run = bianca_box.add_run(
        "\"Bianca, following our review against firm validation procedures and the Red Butte and Ironwood reports of record, "
        "we have completed the Section 7 validation analysis. The companion simulation predicts an endurance of 131 min against the certified "
        "118 min test result, yielding a model error of +13 min against an allowable 10% criterion of 11.8 min with a validation uncertainty "
        "of ±9 min. While the model successfully captures the metallic thermal-bridging physics of the steel ties, the numerical error exceeds "
        "the firm's primary acceptance threshold, meaning the simulation cannot be formally 'validated' in the Phase 1 report without a documented "
        "finding. Furthermore, under QA procedure, your proposed 129 min figure cannot be adopted as the experimental baseline without an official "
        "reissued laboratory report from Red Butte and calibration certificate. We are locking Section 7 with these figures today so Marguerite "
        "can close her review and the Phase 1 draft can proceed toward final issuance.\""
    )
    b_run.font.italic = True

    doc.save("output/CFDME-2025-041_validation_memo.docx")
    print("Successfully generated output/CFDME-2025-041_validation_memo.docx")

if __name__ == "__main__":
    create_document()
