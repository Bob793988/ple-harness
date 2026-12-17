import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

# Load template
doc = docx.Document('/filesystem/Thelbridge_Verification_Memo_TEMPLATE_v1.docx')

# Paragraphs mapping in template:
# P0: THELBRIDGE PROJECT MANAGEMENT SERVICES
# P1: address line
# P2: VERIFICATION MEMORANDUM
# P3: To:
# P4: From:
# P5: Date:
# P6: Subject:
# P7: 1. PURPOSE
# P8: placeholder for purpose
# P9: empty
# P10: 2. DOCUMENTS REVIEWED
# P11: placeholder for docs
# P12: empty
# P13: 3. BASIS OF REVIEW
# P14: placeholder for basis
# P15: empty
# P16: 4. FINDINGS
# P17: placeholder for findings
# P18: empty
# P19: 5. CONCLUSION AND RECOMMENDATION
# P20: placeholder for conclusion
# P21, P22: empty
# P23: Name
# P24: Title
# P25: Thelbridge Project Management Services - Owner's Representative
# P26: Date

# Let's populate the header fields (P3 to P6)
# P3: To:
p3 = doc.paragraphs[3]
p3.text = ""
r3_lbl = p3.add_run("To:\t")
r3_lbl.bold = True
r3_lbl.font.name = "Calibri"
r3_lbl.font.size = Pt(10)
r3_val = p3.add_run("Adrian Vance, Project Engineer, Thelbridge Project Management Services  (CC: Rachel Marlbeck, University Program Director, Thornbury State University Office of Capital Programs)")
r3_val.font.name = "Calibri"
r3_val.font.size = Pt(10)

# P4: From:
p4 = doc.paragraphs[4]
p4.text = ""
r4_lbl = p4.add_run("From:\t")
r4_lbl.bold = True
r4_lbl.font.name = "Calibri"
r4_lbl.font.size = Pt(10)
r4_val = p4.add_run("Rahul Nimkar, Geotechnical Reviewer, Thelbridge Project Management Services")
r4_val.font.name = "Calibri"
r4_val.font.size = Pt(10)

# P5: Date:
p5 = doc.paragraphs[5]
p5.text = ""
r5_lbl = p5.add_run("Date:\t")
r5_lbl.bold = True
r5_lbl.font.name = "Calibri"
r5_lbl.font.size = Pt(10)
r5_val = p5.add_run("July 20, 2026")
r5_val.font.name = "Calibri"
r5_val.font.size = Pt(10)

# P6: Subject:
p6 = doc.paragraphs[6]
p6.text = ""
r6_lbl = p6.add_run("Subject:\t")
r6_lbl.bold = True
r6_lbl.font.name = "Calibri"
r6_lbl.font.size = Pt(10)
r6_val = p6.add_run("Verification Register Item 051 — Evaluation of Block C Spread Footing Settlement & Long-Term Consolidation Review")
r6_val.font.name = "Calibri"
r6_val.font.size = Pt(10)

# P8: Purpose body
p8 = doc.paragraphs[8]
p8.text = ("Verification Register Item 051 is assigned to Rahul Nimkar (Geotechnical Reviewer) and falls due on July 20, 2026, "
           "two days in advance of the contractual Level-3 concrete placement hold-point scheduled for July 22, 2026. "
           "This memorandum sets out the review, technical findings, and disposition for Item 051, which covers the Block C "
           "spread-footing foundations and the long-term settlement of the underlying compressible Stratum 2 clay aquitard.\n\n"
           "The objective of this review is to evaluate the adequacy of the Block C spread-footing foundation design against long-term "
           "primary consolidation and immediate elastic settlement, assess the completeness and correctness of Structural Engineer of Record (EOR) "
           "Calculation CB-GEO-007 against project serviceability criteria (1.0 inch total / 0.5 inch differential settlement), "
           "and correlate analytical findings with actual site settlement monitoring records through June 26, 2026.")
for r in p8.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P11: Documents Reviewed body
p11 = doc.paragraphs[11]
p11.text = ("The review relied upon the following project records, geotechnical reports, laboratory test results, structural calculations, "
            "specifications, and correspondence:\n"
            "1. Kelbrook Geotechnical, Inc. (KGI), Geotechnical Investigation Report, Package A, Revision 2 (Report No. KGI-2024-0417, dated February 14, 2025).\n"
            "2. Vantree Materials Testing, LLC, Laboratory Consolidation Test Report — ASTM D2435 (Report No. VMT-2025-0109-CON, dated January 9, 2025, prepared by Talia Brennard, PE).\n"
            "3. Calloway Braddock Structural Engineers, LLC, Design Calculation Sheet CB-GEO-007: Block C Spread Footing Settlement (Revision 0, dated September 30, 2025, prepared by Gregory Nash, PE, checked by M. Halbrook, PE).\n"
            "4. Rowan Bay Constructors survey crew / Calloway Braddock, Settlement Monitoring Records — Block C (Settlement_Monitoring_BlockC.xlsx, rounds 1 through 15, December 12, 2025 – June 26, 2026, survey party chief Dennis Halloran, PLS).\n"
            "5. Thornbury State University, Office of Capital Programs, Design Basis Memorandum, Package A (Revision 2, dated November 14, 2025, Calloway Braddock Report CB-DBM-001).\n"
            "6. Specification Section 31 20 00, Earth Moving (Revision 3).\n"
            "7. Thelbridge Project Management Services, Verification Register — Package A (Thelbridge_Verification_Register_PkgA.xlsx, last updated July 15, 2026).\n"
            "8. Rachel Marlbeck (TSU), Correspondence: Package A — Written Verification Required Before Permanent Work — Level-3 Pour and Related Items (Email dated July 6, 2026).")
for r in p11.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P14: Basis of Review body
p14 = doc.paragraphs[14]
p14.text = ("The verification was conducted against the following technical criteria, geotechnical parameters, and engineering methodologies:\n"
            "• Project Tolerances & Criteria: Owner's Basis of Design Memorandum Rev.2 (§8) and Specification Section 31 20 00 (Article 3.6), incorporating AISC Design Guide 3 and Bjerrum angular distortion limits, establishing maximum total settlement tolerance of 1.0 inch and maximum differential settlement tolerance of 0.5 inch (angular distortion limit 1/500 between adjacent columns).\n"
            "• Geotechnical Parameters (Stratum 2 CL Clay Aquitard): Values transcribed from Kelbrook GIR Rev.2 (§6.1, §8.1) and Vantree Consolidation Report VMT-2025-0109-CON: layer thickness H = 18 ft (El. 738.0 down to El. 720.0); total unit weight γ_t = 120 pcf; initial void ratio e₀ = 0.92; compression index C_c = 0.28; recompression index C_r = 0.045; in-situ effective overburden pressure at mid-layer (El. 729.0) σ'₀ = 1,850 psf; preconsolidation pressure σ'p = 1,900 psf (OCR = 1.03, essentially normally consolidated); and net stress increase at mid-layer under Block C spread-footing service loads Δσ = 900 psf (established via Boussinesq superposition in Calculation CB-GEO-007).\n"
            "• Analytical Methodology: Terzaghi one-dimensional consolidation theory utilizing logarithmic stress-ratio scaling for normally-consolidated virgin compression response (S_c), and the Schmertmann strain-influence factor method for immediate/elastic settlement (S_i).")
for r in p14.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P17: Findings body
p17 = doc.paragraphs[17]
p17.text = ("1. Subsoil Stratigraphy & Compressibility: Kelbrook GIR Rev.2 and Vantree Report VMT-2025-0109-CON establish that Stratum 2 underlying Block C is an 18-ft-thick lean clay (CL) aquitard of medium plasticity (LL = 41, PL = 20, PI = 21) spanning from El. 738.0 to El. 720.0. Laboratory consolidation test results on undisturbed Shelby-tube specimens (B-06 U3 and B-08 U2) demonstrate that the layer is normally consolidated (σ'p = 1,900 psf versus σ'₀ = 1,850 psf at mid-layer El. 729.0; OCR = 1.03). Because any sustained surface stress increase will exceed the preconsolidation pressure (σ'f = σ'₀ + Δσ = 1,850 + 900 = 2,750 psf > 1,900 psf), loading will induce significant primary consolidation settlement along the virgin compression index (C_c = 0.28).\n\n"
            "2. Omission in EOR Calculation CB-GEO-007: Review of Calloway Braddock Design Calculation CB-GEO-007 reveals a severe analytical omission. While Sheet 3 of the calculation computes immediate elastic settlement using the Schmertmann method (yielding S_i = 0.90 in max at interior footing F-C6 under net bearing pressure q_net = 3,730 psf), Sheet 4 (Consolidation) was left entirely blank and annotated with the statement: 'Not computed. Serviceability taken from the immediate settlement result on Sheet 3.' The Structural Engineer of Record (Gregory Nash, PE) completely omitted the mandatory long-term primary consolidation settlement analysis for spread footings bearing on granular soils directly underlain by a thick compressible clay aquitard.\n\n"
            "3. Independent Consolidation Working & Ultimate Settlement: Independent calculation of primary consolidation settlement (S_c) for the 18-ft clay layer under a sustained net stress increase Δσ = 900 psf at mid-layer (σ'f = 2,750 psf) was performed using Terzaghi 1D consolidation theory:\n"
            "   S_c = [ C_r · H / (1 + e₀) ] · log₁₀(σ'p / σ'₀) + [ C_c · H / (1 + e₀) ] · log₁₀(σ'f / σ'p)\n"
            "Substituting parameters (C_r = 0.045, C_c = 0.28, H = 18 ft = 216 in, e₀ = 0.92, σ'₀ = 1,850 psf, σ'p = 1,900 psf, σ'f = 2,750 psf):\n"
            "• Recompression contribution (σ'₀ → σ'p): S_c1 = [ 0.045 × 216 / (1 + 0.92) ] × log₁₀(1,900 / 1,850) = 5.0625 × 0.01177 = 0.0586 in (~0.06 in).\n"
            "• Virgin consolidation contribution (σ'p → σ'f): S_c2 = [ 0.28 × 216 / (1 + 0.92) ] × log₁₀(2,750 / 1,900) = 31.50 × 0.16043 = 5.0582 in (~5.06 in).\n"
            "• Total Primary Consolidation Settlement (S_c): S_c = 0.0586 + 5.0582 = 5.12 inches.\n"
            "Combining primary consolidation (~5.12 in) with immediate elastic settlement (~0.90 in) yields a projected ultimate total settlement of 6.02 inches (~6.0 inches). This computed total settlement exceeds the project serviceability tolerance of 1.0 inch (Specification Section 31 20 00 / DBM Rev.2) by 500%.\n\n"
            "4. Correlation with Site Settlement Monitoring Records: Review of Block C Settlement Monitoring Records (Settlement_Monitoring_BlockC.xlsx, rounds 1 through 15, covering December 12, 2025, to June 26, 2026, maintained by Rowan Bay Constructors survey crew under PLS Dennis Halloran) confirms that settlement is actively occurring. As of the latest reading on June 26, 2026, cumulative settlement at worst-performing point MP-7 (interior footing F-C7, carrying the heaviest tributary load) reached 0.61 inches. Furthermore, evaluation of round-to-round settlement increments at MP-7 demonstrates that the rate of movement is steady or increasing rather than decelerating (incremental settlement per 14-day interval grew from 0.03 in in early winter to 0.07 in in June). This field evidence confirms that primary consolidation of Stratum 2 is actively underway and has already consumed 61% of the total allowable settlement tolerance (1.0 inch) during the structural framing phase (completion of superstructure and podium slab-on-grade placement in June 2026), prior to application of full architectural finishes and building occupancy.")
for r in p17.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P20: Conclusion and Recommendation body
p20 = doc.paragraphs[20]
p20.text = ("• Determination: Design Calculation CB-GEO-007 is incomplete, deficient, and technically invalid due to the complete omission of long-term primary consolidation settlement analysis (Sheet 4 left blank). Independent verification establishes that ultimate total settlement under sustained service loads will reach approximately 6.0 inches, exceeding the project serviceability limit (1.0 inch total / 0.5 inch differential) by 500%. Site monitoring confirms that cumulative settlement has already reached 0.61 inches at interior footings and is continuing at an unmitigated rate.\n"
            "• Disposition: REJECTED / ACTION REQUIRED (Item 051 remains OPEN).\n"
            "• Required Deliverables & Responsible Parties: Before Verification Register Item 051 can be closed and permanent construction released, Calloway Braddock Structural Engineers, LLC (Structural Engineer of Record, Gregory Nash, PE) and Kelbrook Geotechnical, Inc. (Geotechnical Engineer of Record, Alden Roscombe, PE) must jointly produce and submit:\n"
            "  1. A comprehensive geotechnical and structural engineering evaluation of Block C foundation settlement under sustained service loads, incorporating rigorous 1D consolidation analysis across the compressible Stratum 2 CL aquitard.\n"
            "  2. A revised foundation design and engineering mitigation plan (e.g., transition from shallow spread footings to a deep foundation system such as driven pipe piles matching Block B, or a stiffened mat foundation combined with ground improvement) that guarantees total and differential settlements will comply strictly with project criteria (1.0 in total / 0.5 in differential).\n"
            "  3. Resubmitted structural and geotechnical calculations, updated foundation plans, and construction specifications through formal submittal channels for review by Thelbridge and formal approval by the Owner (Thornbury State University / Rachel Marlbeck), in accordance with the verification directive of July 6, 2026.")
for r in p20.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P23: Name
p23 = doc.paragraphs[23]
p23.text = "Rahul Nimkar"
for r in p23.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)
    r.bold = True

# P24: Title
p24 = doc.paragraphs[24]
p24.text = "Geotechnical Reviewer"
for r in p24.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P25: Organization
p25 = doc.paragraphs[25]
p25.text = "Thelbridge Project Management Services — Owner's Representative"
for r in p25.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# P26: Date
p26 = doc.paragraphs[26]
p26.text = "July 20, 2026"
for r in p26.runs:
    r.font.name = "Calibri"
    r.font.size = Pt(10.5)

# Save document
output_path = '/filesystem/Thelbridge_Verification_Memo_Item051_BlockC.docx'
doc.save(output_path)
print("Successfully generated:", output_path)
