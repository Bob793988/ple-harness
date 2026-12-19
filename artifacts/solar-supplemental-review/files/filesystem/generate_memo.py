import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

def set_cell_background(cell, fill_hex):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), fill_hex)
    tcPr.append(shd)

def set_table_borders(table, color="D3D3D3", sz="4", val="single"):
    tblPr = table._tbl.tblPr
    tblBorders = OxmlElement('w:tblBorders')
    for border_name in ['top', 'left', 'bottom', 'right', 'insideH', 'insideV']:
        border = OxmlElement(f'w:{border_name}')
        border.set(qn('w:val'), val)
        border.set(qn('w:sz'), sz)
        border.set(qn('w:space'), '0')
        border.set(qn('w:color'), color)
        tblBorders.append(border)
    tblPr.append(tblBorders)

doc = docx.Document()

# Set standard margins (1 inch)
for section in doc.sections:
    section.top_margin = Inches(1.0)
    section.bottom_margin = Inches(1.0)
    section.left_margin = Inches(1.0)
    section.right_margin = Inches(1.0)

# Styling helper
def add_para(text="", style='Normal', space_after=6, line_spacing=1.15, bold=False, italic=False, color=None, align=WD_ALIGN_PARAGRAPH.LEFT):
    p = doc.add_paragraph()
    p.alignment = align
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = line_spacing
    if text:
        run = p.add_run(text)
        run.bold = bold
        run.italic = italic
        if color:
            run.font.color.rgb = color
        run.font.name = 'Calibri'
        run.font.size = Pt(11)
    return p

def add_heading_1(text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.line_spacing = 1.15
    run = p.add_run(text)
    run.bold = True
    run.font.name = 'Calibri'
    run.font.size = Pt(13)
    run.font.color.rgb = RGBColor(0, 51, 102) # Navy
    return p

# Letterhead
p_lh1 = add_para("Alleniom Utilities — DER Program Office", bold=True, color=RGBColor(0, 51, 102), space_after=2, align=WD_ALIGN_PARAGRAPH.CENTER)
p_lh1.runs[0].font.size = Pt(14)

p_lh2 = add_para("4200 Veldmere Boulevard, Halston, Alleron 01HA  ·  (612) 555-0100  ·  alleniom.com", italic=True, color=RGBColor(100, 100, 100), space_after=12, align=WD_ALIGN_PARAGRAPH.CENTER)
p_lh2.runs[0].font.size = Pt(9.5)

# Document Title
p_title = add_para("SUPPLEMENTAL REVIEW SCREEN DETERMINATION\n(SUPERSEDING MEMORANDUM)", bold=True, color=RGBColor(0, 51, 102), space_after=12, align=WD_ALIGN_PARAGRAPH.CENTER)
p_title.runs[0].font.size = Pt(12)

# Document Control Table
table_ctrl = doc.add_table(rows=2, cols=5)
table_ctrl.alignment = WD_TABLE_ALIGNMENT.CENTER
set_table_borders(table_ctrl)

ctrl_headers = ['Doc no.', 'Rev', 'Date', 'Owner', 'Supersedes']
ctrl_data = ['IS-BRAM-2025-07-14', 'v2', '07/14/2025', 'Interconnection Studies', 'IS-BRAM-2025-06-25 (v1)']

for i, h in enumerate(ctrl_headers):
    cell = table_ctrl.cell(0, i)
    set_cell_background(cell, '003366')
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(h)
    run.bold = True
    run.font.color.rgb = RGBColor(255, 255, 255)
    run.font.size = Pt(10)

for i, d in enumerate(ctrl_data):
    cell = table_ctrl.cell(1, i)
    set_cell_background(cell, 'F2F4F8')
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(d)
    run.font.size = Pt(10)

add_para("", space_after=6)

# Memo Header Block
p_to = add_para()
p_to.add_run("To:      ").bold = True
p_to.add_run("Meera Vellanki, Manager, Interconnection Studies")

p_from = add_para()
p_from.add_run("From:   ").bold = True
p_from.add_run("Priya Ranganathan, Interconnection Studies")

p_date = add_para()
p_date.add_run("Date:   ").bold = True
p_date.add_run("07/14/2025")

p_subj = add_para()
p_subj.add_run("Subject: ").bold = True
r_subj = p_subj.add_run("Bramwick Commons Solar (1.8 MW, Feeder ALN-214) — Supplemental Review Screen Determination (Superseding Memo IS-BRAM-2025-06-25 v1)")
r_subj.bold = True

add_para("", space_after=6)

# Project Details Table
table_proj = doc.add_table(rows=6, cols=2)
table_proj.alignment = WD_TABLE_ALIGNMENT.CENTER
set_table_borders(table_proj)

proj_rows = [
    ['Item', 'Value'],
    ['Applicant', 'Bramwick Commons Solar LLC'],
    ['Project', 'Bramwick Commons Solar'],
    ['Requested capacity', '1.8 MW (1,800 kW)'],
    ['Point of interconnection', 'Feeder ALN-214'],
    ['Resource type', 'Solar photovoltaic']
]

for r_idx, row in enumerate(proj_rows):
    for c_idx, val in enumerate(row):
        cell = table_proj.cell(r_idx, c_idx)
        p = cell.paragraphs[0]
        run = p.add_run(val)
        run.font.size = Pt(10)
        if r_idx == 0:
            set_cell_background(cell, '003366')
            run.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            set_cell_background(cell, 'F9F9F9' if r_idx % 2 == 1 else 'FFFFFF')
            if c_idx == 0:
                run.bold = True

add_para("", space_after=6)

# Section 1
add_heading_1("1. Project & Supersession Background")
add_para("Bramwick Commons Solar LLC (the applicant) submitted an interconnection application for Bramwick Commons Solar, a 1.8 MW solar photovoltaic generating facility proposing to interconnect to Feeder ALN-214. Following the failure of initial fast-track screening under the Alleniom DER Interconnection Standard (DIS-01 Rev 4), the application was routed to supplemental review.")
add_para("On June 25, 2025, Interconnection Studies issued Supplemental Review Memorandum IS-BRAM-2025-06-25 (v1), which concluded that Screen D failed and required the issuance of a Study Agreement. That memorandum was countersigned on the same date.")
add_para("Pursuant to the comprehensive program-wide supplemental-review re-evaluation directed by Regulatory Affairs (Tasking Memo dated 07/01/2025, under VP Distribution Operations Directive DIR-2025-0627), and in accordance with the mandatory review and supersession provisions of the Supplemental Review Procedure (SRP-3 Rev 3 §4 and §6), Interconnection Studies has re-examined the authoritative feeder interval record for ALN-214. This memorandum formally supersedes Memorandum IS-BRAM-2025-06-25 (v1) in its entirety, correcting the minimum load basis and reversing the screen determination and study agreement requirement.")

# Section 2
add_heading_1("2. Screen Applied")
add_para("Screen D — 100%-of-minimum-load screen for solar, evaluated pursuant to §4 of the Supplemental Review Procedure (SRP-3 Rev 3, effective February 10, 2025). Under SRP-3 Rev 3 §4, the evaluation criteria are explicitly defined as follows:")
p_bullet1 = add_para("• Statutory Daytime Window: For solar DER, the minimum load used in Screen D must be the minimum load observed within the daytime window 10:00–16:00 local clock time, determined from authoritative feeder AMI interval data.", style='List Bullet')
p_bullet2 = add_para("• Exclusion of Overnight Minimums: The absolute overnight minimum load shall NOT be used under any circumstances for solar supplemental review.", style='List Bullet')
p_bullet3 = add_para("• Passing Criterion: The requested DER nameplate capacity must be less than or equal to ($\le$) this daytime-window minimum load for the site to pass Screen D.", style='List Bullet')

# Section 3
add_heading_1("3. Analysis & Data Review")
add_para("To establish the correct minimum load for Feeder ALN-214, Interconnection Studies reviewed the authoritative feeder AMI interval data extracted from the Alleniom AMI Data Warehouse and published on file as ALN-214_AMI_Interval_Load_Export.xlsx. The data parameters and analytical findings are detailed below:")

table_ana = doc.add_table(rows=6, cols=2)
table_ana.alignment = WD_TABLE_ALIGNMENT.CENTER
set_table_borders(table_ana)

ana_rows = [
    ['Parameter', 'Value'],
    ['Subject feeder', 'ALN-214'],
    ['Data source', 'Alleniom AMI Data Warehouse — feeder-aggregate interval data (ALN-214_AMI_Interval_Load_Export.xlsx)'],
    ['Data window', 'July 1, 2024 – June 30, 2025 (12 complete calendar months; 35,040 total 15-minute intervals)'],
    ['Interval cadence', 'Fifteen (15) minutes (aligned to feeder AMI collection cadence)'],
    ['Daytime-window minimum load identified', '2.4 MW (2,400 kW), observed at 11:30 AM on February 12, 2025']
]

for r_idx, row in enumerate(ana_rows):
    for c_idx, val in enumerate(row):
        cell = table_ana.cell(r_idx, c_idx)
        p = cell.paragraphs[0]
        run = p.add_run(val)
        run.font.size = Pt(10)
        if r_idx == 0:
            set_cell_background(cell, '003366')
            run.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            set_cell_background(cell, 'F9F9F9' if r_idx % 2 == 1 else 'FFFFFF')
            if c_idx == 0:
                run.bold = True

add_para("", space_after=6)
add_para("Data Evaluation & Filtering:")
add_para("1. Complete Annual Window: The dataset comprises 35,040 consecutive 15-minute intervals covering exactly twelve complete calendar months (07/01/2024 through 06/30/2025).")
add_para("2. Daytime Window Filter: Filtering the dataset for interval start times falling strictly within the statutory window of 10:00–16:00 local clock time yielded exactly 9,125 evaluated intervals.")
add_para("3. Outage Review: Review of the feeder operating log confirmed zero interval exclusions for known feeder outages, load transfers, or planned switching during the reviewed period.")
add_para("4. Root-Cause Basis for Revision: Superseded memo v1 incorrectly utilized an absolute overnight minimum load of 1.1 MW observed at 03:45 AM on March 23, 2025. As explicitly mandated by SRP-3 Rev 3 §4, the absolute overnight minimum is prohibited for solar screening. Recomputation over the mandatory 10:00–16:00 daytime window establishes the correct minimum feeder load of 2.4 MW (2,400 kW) at 11:30 AM on February 12, 2025.")

# Section 4
add_heading_1("4. Comparison & Determination")
add_para("The requested solar nameplate capacity is compared against the authoritative daytime-window minimum load for Feeder ALN-214 in the table below:")

table_comp = doc.add_table(rows=2, cols=3)
table_comp.alignment = WD_TABLE_ALIGNMENT.CENTER
set_table_borders(table_comp)

comp_headers = ['Requested capacity', 'Feeder daytime minimum load', 'Screen Result']
comp_data = ['1.8 MW (1,800 kW)', '2.4 MW (2,400 kW)', 'PASS']

for i, h in enumerate(comp_headers):
    cell = table_comp.cell(0, i)
    set_cell_background(cell, '003366')
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(h)
    run.bold = True
    run.font.color.rgb = RGBColor(255, 255, 255)
    run.font.size = Pt(10)

for i, d in enumerate(comp_data):
    cell = table_comp.cell(1, i)
    set_cell_background(cell, 'F2F4F8' if i == 2 else 'FFFFFF')
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(d)
    run.font.size = Pt(10)
    run.bold = (i == 2)
    if i == 2:
        run.font.color.rgb = RGBColor(0, 102, 0) # Green for PASS

add_para("", space_after=6)
add_para("Determination:")
add_para("Because the requested solar capacity of 1.8 MW is less than or equal to the daytime minimum load of 2.4 MW (1.8 MW ≤ 2.4 MW), Screen D successfully PASSES. The prior failure determination in Memorandum IS-BRAM-2025-06-25 (v1) is hereby rescinded as erroneous under SRP-3 Rev 3.")

# Section 5
add_heading_1("5. Recommendation")
add_para("Advance the application without a Study Agreement. Reversing the Study Agreement requirement issued in memo v1, Bramwick Commons Solar LLC is released to proceed on the fast-track / supplemental-review interconnection path. No system impact study is required under Screen D.")

# Section 6
add_heading_1("6. Disposition")
add_para("The following actions are ordered to execute this superseding determination:")
add_para("1. Return the supplemental review file to the Interconnection Studies queue with a passed-screen flag on Feeder ALN-214.", style='List Bullet')
add_para("2. Notify the applicant (Bramwick Commons Solar LLC) of the updated screen determination and formally rescind the Study Agreement package previously issued.", style='List Bullet')
add_para("3. Lift the administrative hold on the advancement of the PXA record for Bramwick Commons Solar in the active queue.", style='List Bullet')
add_para("4. Flag earlier Memorandum IS-BRAM-2025-06-25 (v1) as 'SUPERSEDED' in the application file and attach a cross-reference to this superseding memorandum pursuant to SRP-3 Rev 3 §6 and Regulatory Affairs Tasking Memo §3.9.", style='List Bullet')

add_para("", space_after=12)

# Signatures
p_sig = add_para("Signed:")
p_sig1 = add_para("Priya Ranganathan")
p_sig1.runs[0].bold = True
add_para("Staff Analyst, Interconnection Studies")
add_para("Alleniom Utilities")
add_para("priya.ranganathan@alleniom.com")
add_para("07/14/2025")

add_para("", space_after=6)

p_rev = add_para("Reviewed & Countersigned:")
p_rev1 = add_para("/s/ Meera Vellanki")
p_rev1.runs[0].bold = True
p_rev2 = add_para("Meera Vellanki")
p_rev2.runs[0].bold = True
add_para("Manager, Interconnection Studies")
add_para("Alleniom Utilities")
add_para("meera.vellanki@alleniom.com")
add_para("07/14/2025")

add_para("", space_after=6)

p_foot1 = add_para("File: /DER_Program/Studies/Bramwick_Commons_Screening_Memo.docx")
p_foot1.runs[0].font.size = Pt(9)
p_foot1.runs[0].font.color.rgb = RGBColor(120, 120, 120)

p_foot2 = add_para("Reference standards: SRP-3 Rev 3 §4 & §6 (Supplemental Review Procedure); Regulatory Affairs Tasking Memo §3.9 (DIR-2025-0627)")
p_foot2.runs[0].font.size = Pt(9)
p_foot2.runs[0].font.color.rgb = RGBColor(120, 120, 120)

doc.save("Bramwick_Commons_Screening_Memo.docx")
print("Successfully generated Bramwick_Commons_Screening_Memo.docx")
