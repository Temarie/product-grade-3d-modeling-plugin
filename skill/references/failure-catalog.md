# Failure Catalog

## Requirements and Scale

- **Wrong units or 25.4x scale error**: state millimeters in source/spec; inspect
  bounding box after every export and reimport.
- **Image estimate treated as measurement**: label evidence; request caliper or
  official drawing; release only a prototype/coupon.
- **Wrong revision or component variant**: capture exact SKU and datasheet revision.
- **Overall dimensions pass but interfaces fail**: contract critical openings,
  hole positions, button travel, and mating surfaces separately.

## Source and Modeling

- **Preview blocks exported**: isolate keepouts/reference geometry in non-export
  layers/modules; render one printable part at a time.
- **Bodies touch but are not united**: use positive overlap or validated fusion;
  inspect component count and section views.
- **Hidden duplicate/internal surfaces**: inspect topology and sliced cross-sections.
- **Boolean slivers/zero-thickness edges**: change construction order or overlap;
  avoid coplanar Boolean boundaries.
- **Transforms not applied**: apply scale/rotation before mesh export and verify
  world-space dimensions.
- **Mirrored normals/winding**: repair in source when possible; re-audit.

## Assembly

- **Parts fit in final position but cannot be inserted**: simulate insertion and
  tool paths; enlarge access or change split.
- **Connector opening fits socket but not plug**: model the plug, strain relief,
  hand clearance, and bend radius.
- **Cover traps wires**: allocate routing channels and closing clearance.
- **Screw bosses crack or strip**: select material/insert, pilot size, engagement,
  boss diameter, fillet, and edge distance.
- **Button/keycap collides**: include full travel and neighboring envelope.
- **Display window shows PCB or clips active pixels**: contract active area,
  bezel, board envelope, and mounting depth.

## Mesh and Interchange

- **ASCII STL rejected by supplier**: also provide binary STL.
- **STL expected to carry color**: use 3MF for colors/components; add color notes.
- **Auto-repair fills intentional openings**: never overwrite original; compare
  dimensions, volume, facets, components, and renders; manually approve.
- **Self-intersection missed by one tool**: use independent readers/validators.
- **STEP opens as surfaces or empty**: validate BRep solids in FreeCAD or another
  CAD kernel and reimport in a fresh process.
- **3MF opens but build plate is empty**: verify build items and object references.

## Slicing and Printing

- **Model imports but creates no layers**: slicer smoke test with pinned profile.
- **Tiny first-layer islands**: inspect first layer and reorient/add brim/support.
- **Walls vanish in slicer**: compare feature width to nozzle/process limits.
- **Support cannot be removed**: revise split/orientation or add access.
- **Orientation changes fit/strength**: release orientation and process notes.

## Packaging

- **ZIP contains stale or wrong revision**: generate from a clean delivery folder.
- **Unsafe paths, symlinks, duplicate names, or unsigned manifests**: reject
  during package validation.
- **Chinese/special paths fail at supplier**: use ASCII filenames; content may be
  multilingual.
- **Archive opens but files are damaged**: extract into a new directory, verify
  hashes, and rerun model audits.
- **Repair is packaged without full rerun**: block release until G0-G10 pass twice.

## Repair Policy

1. Preserve original and its hash.
2. Diagnose source cause.
3. Prefer fixing the parametric/BRep/mesh master.
4. If a mesh repair is unavoidable, write a new revision.
5. Record tool, options, before/after metrics, and visual comparison.
6. Rerun all gates and rebuild the package.
7. Never upgrade `DIGITAL_PASS` to `PHYSICAL_VALIDATED` without contract-bound
   physical evidence, a separately trusted inspector signature, and a valid
   release-authority signature.
8. Reject undeclared geometry, stale archives, weak/non-RSA keys, key symlinks,
   unbounded 3MF component expansion, and any archive whose manifest signature
   fails before opening model files in external readers.
