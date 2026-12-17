I have designed, implemented, and verified the 3D BIM model for the phased data-center campus on parcel `p6_002` (`submission/model.ifc`).

### Summary of Deliverable & Key Results
- **Path:** `submission/model.ifc`
- **Format:** ISO-10303-21 STEP Physical File text format adhering to schema **IFC4**, SI metre length units (`IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)`), single `IfcProject`, `IfcSite`, and all 7 program buildings modeled as extruded-solid `IfcBuilding` geometries with corresponding `IfcBuildingStorey` entities and `DCD_Layout` identity property sets.
- **Embedded Networks & Graph Payload (`DCD_Networks`):** Stored as a property set on the `IfcSite`, serializing the complete road network, medium-voltage power lines (`mv_power`), and typed connectivity graph (`nodes` and `edges` with `via` references).
- **Key Design Results & Compliance:**
  - **Setbacks & Wetlands:** All non-exempt buildings maintain $\ge 18\text{ m}$ setback from parcel lot lines and $\ge 8\text{ m}$ buffer from delineated wetlands (`WET1`, `WET2`), routing access roads and medium-voltage cables through the narrow upland corridor between them without crossing wetlands.
  - **Phasing & Standalone Compliance:** Delivered in two phases (`DH_P1`, `SUB`, `CTP`, `GEN`, `BRM`, `RET` in Phase 1; `DH_P2` in Phase 2). Phase 1 operates standalone and complies fully with its independent utility cost cap.
  - **Lot Coverage:** Total building footprint (excluding berms and retention basins) is $12,100\text{ m}^2$ ($\le 13,529.6\text{ m}^2$, i.e., 13.5% vs 15.1% max limit).
  - **Hazard Separation:** Class H-1 generator yard (`GEN`) maintains $\ge 28\text{ m}$ separation from all occupied structures (`DH_P1`, `DH_P2`, `SUB`, `CTP`).
  - **Noise Limits & Screening:** Cumulative sound levels at residential receptors `R1` and `R2` are strictly below the 42.35 dB(A) limit, accounting for spherical spreading and 10 dB insertion loss from barrier blocking by intervening berms and structures. Generator yard and fuel storage are visually screened from receptor viewpoints.
  - **Cost Caps:** Phase 1 utility cost is 282.0 ($\le 314$) and total campus utility cost is 415.0 ($\le 473$).