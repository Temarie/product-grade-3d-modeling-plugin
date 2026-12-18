# Capability Map

Use this map to decide which parts of the skill apply. A request may span several
capabilities; do not reduce a product request to mesh generation alone.

## 1. Multimodal Requirement Capture

- Read photographs, screenshots, sketches, existing meshes, CAD files, product
  listings, datasheets, and written constraints.
- Separate observed facts, measured dimensions, manufacturer dimensions,
  estimates, preferences, and unresolved questions.
- Record image perspective, occlusion, missing views, scale uncertainty, and
  likely visual distortion.
- Never present a dimension inferred from a single image as measured truth.

## 2. Product and Industrial Design

- Establish use case, user, environment, ergonomics, interaction, appearance,
  material, manufacturing process, maintenance, and end-of-life needs.
- Design visible form and hidden architecture together.
- Preserve the intended visual identity without sacrificing access, strength,
  wiring, thermal behavior, or assembly.

## 3. Parametric Mechanical Modeling

- Dimension-critical housings, brackets, adapters, mechanisms, jigs, fixtures,
  mounts, fastener systems, panels, and interfaces.
- Use named parameters, datums, constraints, assertions, and part selectors.
- Keep source-of-truth geometry editable; avoid STL as the master.

## 4. Organic and Character Modeling

- Sculpt or polygon-model faces, creatures, props, toys, and smooth consumer
  forms in Blender or equivalent tools.
- For game/VFX assets, also validate topology budget, UVs, normals, materials,
  textures, rig/export conventions, LODs, naming, scale, and target-engine import.
- Retopologize, make watertight, establish wall thickness, split for printing,
  and add mechanical interfaces through a BRep or controlled mesh workflow.

## 5. Assemblies and Enclosures

- Build component envelopes from measurements or official drawings.
- Check insertion path, removal path, connector access, cable bend radius,
  button travel, screen visibility, heat, ventilation, fasteners, and tool access.
- Produce exploded views, bill of materials, assembly order, and service plan.

## 6. Engineering Drawings

- Produce orthographic, section, detail, exploded, and interface drawings.
- Dimension from datums; identify critical-to-function dimensions and tolerances.
- Include revision, units, scale, material, finish, quantity, and inspection notes.

## 7. Manufacturing Design

- FDM, resin, CNC, laser cutting, sheet fabrication, casting, molding, or hybrid.
- Apply process-specific minimum walls, overhangs, supports, shrinkage,
  anisotropy, tool access, draft, fillets, and post-processing allowances.
- Use fit coupons before a large print when physical interfaces are uncertain.

## 8. Export and Interchange

- Source file plus STEP for editable mechanical interchange.
- 3MF for print projects, units, components, colors, and slicer settings.
- Binary STL only as a compatibility mesh.
- OBJ/MTL or glTF for textured visualization, not precision mechanical exchange.

## 9. Verification and Repair

- Syntax/build, topology, dimensions, components, tolerances, assembly, DFM,
  cross-software reopen, slicing, archive safety, and checksum validation.
- Repairs create a new file, preserve the original, document changes, and rerun
  the full gate. Never auto-accept a repaired mesh.

## 10. Release and Physical Validation

- Package source, interchange, print, drawings, renders, notes, validation, and
  hashes with ASCII-safe paths.
- `DIGITAL_PASS` means a signed archive passes all digital gates and complete
  post-extraction reruns.
- `PHYSICAL_VALIDATED` additionally requires documented first-article evidence
  bound to that authenticated release and signed by a separately trusted
  physical inspector.
- Executable release rebuilds are built in for OpenSCAD, Blender, and FreeCAD.
  Other native CAD formats are reference attachments until a tested adapter and
  two independent readers are available.
