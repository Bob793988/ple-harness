import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

def create_verification_memo():
    doc = docx.Document()
    
    # Page setup - 0.75 in top/bottom, 0.875 in left/right (matching template)
    for section in doc.sections:
        section.top_margin = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin = Inches(0.875)
        section.right_margin = Inches(0.875)
        
    # Helper function for adding paragraphs with Calibri font
    def add_p(text='', bold=False, size=11, space_before=0, space_after=6, align=WD_ALIGN_PARAGRAPH.LEFT):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_before = Pt(space_before)
        p.paragraph_format.space_after = Pt(space_after)
        if text:
            run = p.add_run(text)
            run.font.name = 'Calibri'
            run.font.size = Pt(size)
            run.bold = bold
        return p

    def add_heading_1(text):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(4)
        run = p.add_run(text)
        run.font.name = 'Calibri'
        run.font.size = Pt(12)
        run.bold = True
        run.font.color.rgb = RGBColor(0, 0, 0)
        return p

    # Header block
    p0 = add_p("THELBRIDGE PROJECT MANAGEMENT SERVICES", bold=True, size=12, space_after=2)
    p1 = add_p("500 South High Street, Suite 720, Columbus, OH 43215  |  (614) 555-0125  |  thelbridgepm.com", size=8, space_after=12)
    p2 = add_p("VERIFICATION MEMORANDUM", bold=True, size=11, space_after=12)
    
    # Metadata fields with bold labels
    def add_meta(label, value):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(3)
        r1 = p.add_run(label + "\t")
        r1.font.name = 'Calibri'
        r1.font.size = Pt(10)
        r1.bold = True
        r2 = p.add_run(value)
        r2.font.name = 'Calibri'
        r2.font.size = Pt(10)
        r2.bold = False
        return p

    add_meta("To:", "Adrian Vance, Project Engineer, Thelbridge Project Management Services")
    add_meta("From:", "Rahul Nimkar, Geotechnical Reviewer, Thelbridge Project Management Services")
    add_meta("CC:", "Rachel Marlbeck, University Program Director, Thornbury State University")
    add_meta("Date:", "July 20, 2026")
    add_meta("Subject:", "Verification Memorandum: Package A Verification Register Item 051 — Block C Spread Footings and Long-Term Settlement")

    # Divider space
    add_p("", space_after=6)

    # 1. PURPOSE
    add_heading_1("1.  PURPOSE")
    p_pur = add_p(
        "This verification memorandum addresses Item 051 on the Package A Verification Register, assigned to "
        "Rahul Nimkar, Geotechnical Reviewer, falling due on July 20, 2026 (two days prior to the scheduled Level-3 "
        "concrete placement). The purpose of this evaluation is to determine the completeness, analytical adequacy, "
        "and serviceability compliance of the geotechnical and structural settlement design for the Block C spread-footing "
        "foundations. Block C comprises a six-story student housing structure founded on shallow spread footings "
        "bearing in Stratum 1 sand, which overlies a compressible Stratum 2 CL clay aquitard. This evaluation tests "
        "the submitted design against project serviceability settlement tolerances established in the Owner's Basis of "
        "Design (maximum total settlement ≤ 1.0 in, maximum differential settlement ≤ 0.5 in, and angular distortion ≤ 1/500).",
        size=10.5, space_after=10
    )

    # 2. DOCUMENTS REVIEWED
    add_heading_1("2.  DOCUMENTS REVIEWED")
    p_doc_intro = add_p("The verification review relied upon the following project record documents:", size=10.5, space_after=4)
    
    docs = [
        "Geotechnical Investigation Report: Kelbrook Geotechnical, Inc., Report KGI-2024-0417 Rev.2, 'Geotechnical Investigation Report — Package A Expansion,' dated February 14, 2025.",
        "Laboratory Consolidation Test Report: Vantree Materials Testing, LLC, Report VMT-2025-0109-CON, 'One-Dimensional Consolidation Properties of Cohesive Soils (ASTM D2435),' dated January 9, 2025 (Samples B-06 U3, El. 727.5 ft; B-08 U2, El. 731.0 ft).",
        "Structural/Geotechnical Calculation: Calloway Braddock Structural Engineers, Calculation CB-GEO-007, 'Block C Spread Footing Settlement,' dated September 30, 2025 (G. Nash, PE, Structural Engineer of Record; M. Halbrook, PE, Checker).",
        "Field Settlement Monitoring Records: Rowan Bay Constructors, Inc., Settlement Monitoring Records — Block C, workbook SM-BLKC-2026-Rev14.xlsx, latest reading dated June 26, 2026 (Round 15 survey by Dennis Halloran, PLS).",
        "Project Specification: Specification Section 31 20 00 'Earth Moving' (Rev.3, issued November 15, 2024).",
        "Geotechnical Index Test Data: Vantree / Kelbrook laboratory index test results (Geotech_Index_Test_Data.xlsx).",
        "Verification Register: Thelbridge Review Comment and Verification Register — Package A (Item 051 entry, assigned July 10, 2026).",
        "Owner's Basis of Design: Thelbridge Project Management Services, Owner's Basis of Design Memorandum Rev.2 (issued June 12, 2025)."
    ]
    for d in docs:
        p = doc.add_paragraph(style='List Bullet')
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(3)
        r = p.add_run(d)
        r.font.name = 'Calibri'
        r.font.size = Pt(10.5)

    add_p("", space_after=4)

    # 3. BASIS OF REVIEW
    add_heading_1("3.  BASIS OF REVIEW")
    p_basis_intro = add_p("The review was conducted against the following governing criteria, standards, and analytical methods:", size=10.5, space_after=4)
    
    bases = [
        "Serviceability Settlement Criteria: Owner's Basis of Design Memorandum and structural specifications governing Block C spread footings: Maximum total settlement ≤ 1.0 in, maximum differential settlement between adjacent columns ≤ 0.5 in, and angular distortion ≤ 1/500.",
        "Testing Standards: ASTM D2435 (Standard Test Method for One-Dimensional Consolidation Properties of Soils Using Incremental Loading).",
        "Analytical Methods: Schmertmann et al. (1978) strain-influence factor method for immediate (elastic) settlement analysis of granular soils; standard 1D consolidation theory (Terzaghi's theory of primary consolidation) for fine-grained compressible clay aquitards.",
        "Standard Engineering Practice: Established geotechnical engineering principles for spread footings founded in upper granular strata underlain by compressible cohesive aquitards, including stress distribution via Boussinesq/Newmark theory."
    ]
    for b in bases:
        p = doc.add_paragraph(style='List Bullet')
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(3)
        r = p.add_run(b)
        r.font.name = 'Calibri'
        r.font.size = Pt(10.5)

    add_p("", space_after=4)

    # 4. FINDINGS
    add_heading_1("4.  FINDINGS")
    p_find_intro = add_p("The detailed engineering audit of Verification Register Item 051 yielded the following numbered findings:", size=10.5, space_after=6)

    findings = [
        ("Finding 1 — Subsurface Stratigraphy and Design Parameters",
         "Review of Kelbrook GIR (KGI-2024-0417 Rev.2) and Calloway Braddock Calculation CB-GEO-007 (Sheet 2 and Sheet 5) establishes "
         "the subsurface profile at Block C: Existing grade is at El. 750.0 ft; underside of footing design is at El. 740.5 ft "
         "(~2.5 ft embedment in Stratum 1 SP-SM sand, γ = 118 pcf). Stratum 2 CL clay aquitard extends from El. 738.0 ft to El. 720.0 ft "
         "(H = 18 ft = 216 in), with total unit weight γ = 120 pcf. Laboratory consolidation test results from Vantree Report "
         "VMT-2025-0109-CON (Samples B-06 U3 and B-08 U2) indicate an initial void ratio e₀ = 0.92, compression index Cc = 0.28, "
         "recompression index Cr = 0.045, in-situ effective overburden pressure at mid-layer (El. 729.0 ft) σ'₀ = 1,850 psf, and "
         "preconsolidation pressure σ'p = 1,900 psf (Casagrande construction), yielding an overconsolidation ratio OCR = 1.03 "
         "(essentially normally consolidated). Applied maximum column service load at interior footing F-C6 (P_DL = 322 kips, "
         "P_LL = 110 kips, footing size 10.5 × 10.5 ft) results in net bearing pressure q_net = 3,730 psf and stress increase "
         "at mid-depth of Stratum 2 clay Δσ = 900 psf (total final effective stress σ'f = σ'₀ + Δσ = 1,850 + 900 = 2,750 psf)."),
        
        ("Finding 2 — Immediate (Elastic) Settlement Evaluation",
         "Review of Calculation CB-GEO-007 (Sheet 3) using the Schmertmann et al. strain-influence factor method confirms that "
         "the immediate elastic settlement Sᵢ for the governing interior footing F-C6 is 0.90 in (0.9 in), with differential "
         "settlement between adjacent footings computed as 0.2 in. Both values satisfy project serviceability criteria "
         "(1.0 in total and 0.5 in differential)."),
        
        ("Finding 3 — Omission of Long-Term Consolidation Analysis & Independent Check",
         "Review of Calculation CB-GEO-007 (Sheet 4) reveals that explicit primary consolidation settlement analysis for the 18-ft "
         "compressible Stratum 2 CL clay layer was omitted, with the calculation noting: 'Not computed. Serviceability taken "
         "from the immediate settlement result on Sheet 3.' An independent engineering check performed by Thelbridge using standard "
         "1D consolidation theory (Terzaghi's method) for the 18-ft clay aquitard (H = 216 in, e₀ = 0.92, Cc = 0.28, Cr = 0.045, "
         "σ'₀ = 1,850 psf, σ'p = 1,900 psf, Δσ = 900 psf, σ'f = 2,750 psf) yields a computed primary consolidation settlement:\n\n"
         "Sc = [ (Cr · H / (1 + e₀)) · log₁₀(σ'p / σ'₀) ] + [ (Cc · H / (1 + e₀)) · log₁₀(σ'f / σ'p) ]\n"
         "Sc = [ (0.045 · 216 / 1.92) · log₁₀(1900 / 1850) ] + [ (0.28 · 216 / 1.92) · log₁₀(2750 / 1900) ]\n"
         "Sc = 0.11 in + 5.01 in = 5.12 inches\n\n"
         "(or up to 5.42 inches if fully normally consolidated assuming C_c only from initial stress). This primary consolidation "
         "settlement (5.1 to 5.4 inches) substantially exceeds (by more than 400%) the allowable total settlement criterion of "
         "1.0 inch. The omission of this analysis in Calculation CB-GEO-007 represents a critical design oversight."),
        
        ("Finding 4 — Field Monitoring Correlation and Acceleration",
         "Review of Rowan Bay Constructors Settlement Monitoring Records for Block C (SM-BLKC-2026-Rev14.xlsx, Round 15 readings "
         "dated June 26, 2026) shows that cumulative settlement has reached -0.61 in at interior footing F-C7 (Monitoring Point MP-7), "
         "which is already at 61% of the total allowable settlement limit (1.0 in) before the structure has received its full "
         "superstructure dead load and finishes. Field survey logs and rate analyses indicate that the settlement rate is not "
         "stabilizing; incremental settlement is actively accelerating under sequential framing (Levels 1 through 3), masonry "
         "partition installation, and podium slab concrete placement during June 2026. This field behavior directly corroborates "
         "the analytical consolidation risk and confirms that spread footings founded above the compressible clay aquitard are "
         "undergoing progressive settlement consistent with primary consolidation.")
    ]

    for title, body in findings:
        p_t = doc.add_paragraph()
        p_t.paragraph_format.space_before = Pt(8)
        p_t.paragraph_format.space_after = Pt(2)
        rt = p_t.add_run(title)
        rt.font.name = 'Calibri'
        rt.font.size = Pt(11)
        rt.bold = True
        
        p_b = doc.add_paragraph()
        p_b.paragraph_format.space_before = Pt(0)
        p_b.paragraph_format.space_after = Pt(6)
        rb = p_b.add_run(body)
        rb.font.name = 'Calibri'
        rb.font.size = Pt(10.5)

    add_p("", space_after=4)

    # 5. CONCLUSION AND RECOMMENDATION
    add_heading_1("5.  CONCLUSION AND RECOMMENDATION")
    
    p_conc = add_p(
        "Disposition: NOT VERIFIED / REJECTED. Item 051 on the Package A Verification Register cannot be closed. "
        "The submitted settlement calculation (Calculation CB-GEO-007) is incomplete and fails to account for primary "
        "consolidation settlement of the compressible Stratum 2 CL clay aquitard. Independent analysis demonstrates "
        "that long-term settlement will reach 5.1 to 5.4 inches, exceeding the allowable total settlement of 1.0 inch by "
        "more than 400%. Furthermore, field monitoring records confirm that cumulative settlement has already reached "
        "-0.61 in (61% of total allowance) and is actively accelerating under intermediate structural loads.",
        size=10.5, space_after=8
    )
    
    p_act = add_p(
        "Action Required & Responsible Party: The Structural Engineer of Record (EOR), Calloway Braddock Structural "
        "Engineers, LLC (Attention: Gregory Nash, PE), in coordination with the Geotechnical Engineer of Record, "
        "Kelbrook Geotechnical, Inc., must prepare and submit a revised/supplemental engineering calculation and "
        "mitigation report addressing the long-term primary consolidation settlement of the 18-ft CL clay aquitard "
        "beneath Block C spread footings. The submittal must demonstrate compliance with project serviceability criteria "
        "(1.0 in total / 0.5 in differential settlement) or provide an engineered foundation redesign / mitigation scheme "
        "(such as ground improvement, underpinning, or conversion to deep foundations) prior to the planned Level-3 "
        "concrete placement and full structural loading.",
        size=10.5, space_after=16
    )

    # Signature block
    add_p("Rahul Nimkar", bold=True, size=11, space_after=2)
    add_p("Geotechnical Reviewer", size=10.5, space_after=2)
    add_p("Thelbridge Project Management Services — Owner's Representative", size=10.5, space_after=2)
    add_p("Date: July 20, 2026", size=10.5, space_after=0)

    doc.save("Thelbridge_Verification_Memo_Item051_BlockC.docx")
    print("Successfully generated Thelbridge_Verification_Memo_Item051_BlockC.docx")

if __name__ == "__main__":
    create_verification_memo()
