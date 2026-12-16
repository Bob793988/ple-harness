I have successfully completed the MEP routing and BIM coordination task for the data hall (`dc_model hall_seed005_d100`).

### Summary of Deliverables & Key Results

1. **Model Generation Script (`output/solution.py`)**
   - **Contents:** A self-contained Python 3 script utilizing `ifcopenshell` and `numpy` to procedurally build the complete data hall background, structural grid and columns, raised access floor, 94 IT cabinets, perimeter CRAHs, PDUs, containment systems, 104 sprinkler heads, and three overhead services (telecom cable tray, power busway, and insulated chilled water pipe), along with support hangers and drop connections. Includes property set definitions (`Pset_DCM_*`) and strict validation using `express_rules=True`.

2. **Coordinated 3D IFC Model (`output/model.ifc` / `sys.argv[1]`)**
   - **Contents:** A fully compliant IFC4 BIM model featuring the mandatory spatial hierarchy (`IfcProject` → `IfcSite` → `IfcBuilding` → `IfcBuildingStorey`), millimetre project units with meter-scale placement matrix translations, 2D extruded profile geometries, exact element class mappings, and zero-clash MEP routing adhering to all headroom, separation, and clearance constraints.

3. **Drawing-Note Reconciliation Log (`output/reconciliation.json`)**
   - **Contents:** A JSON diagnostic log detailing how numeric clearances, sizes, and spacing notes extracted from all seven drawing sheets (`A-101`, `A-301`, `A-601`, `A-602`, `E-101`, `F-101`, `M-101`) were reconciled and applied in the coordination model.