# Modeling Routes

## Route Selection

### Parametric BRep

Use FreeCAD, a commercial CAD tool, or another BRep system when dimensions,
datums, mating features, threads, fillets, assemblies, drawings, or STEP exchange
matter. Prefer this route for mechanical products and enclosures.

Deliver:

- Editable source.
- STEP AP242/AP214 as appropriate.
- Derived 3MF/STL exports.
- Drawings generated from the controlled model.

### OpenSCAD

Use for regular, algorithmic, configurable, or repeatable geometry. Name every
critical parameter, add assertions, isolate printable parts with a selector, and
keep preview/keepout geometry outside exported modules.

Render with hard warnings and parameter checks using `scripts/openscad_export.py`.

### Blender / Mesh Workflow

Use for organic, sculpted, character, textured, or visually complex geometry.
Apply transforms, remove internal surfaces, establish thickness, make watertight,
and verify scale in millimeters. Add dimension-critical interfaces using precise
construction or transfer the organic shell into a BRep/hybrid workflow.

### Hybrid

Use separate masters when a product combines organic appearance and precise
mechanics:

1. Mechanical skeleton, interfaces, fasteners, and keepouts in BRep CAD.
2. Organic exterior in Blender.
3. Exchange controlled reference geometry.
4. Boolean/split only in a tool that preserves the required accuracy.
5. Verify the assembled export, not only each source.

## Source-of-Truth Rules

- Never make STL the only master when future edits or exact dimensions matter.
- One parameter or datum owns each critical dimension.
- Derive exports; do not hand-edit released meshes without updating the master.
- Use revisioned output directories; never overwrite an approved release.
- Keep visual reference blocks, collision envelopes, and annotations in named
  non-export layers/modules.
- Record the units and coordinate system in source and project spec.

## Part Splitting

Split based on assembly, print orientation, material/color, service access,
support avoidance, and replacement. For each split define:

- Mating geometry and clearance.
- Alignment features and anti-reversal.
- Fastening method.
- Insertion/removal direction.
- Seam visibility.
- Tool access.
- Maximum stress and print anisotropy.
- Quantity and color.

Check that every internal part can physically pass through the chosen opening.
Static non-interference is insufficient if insertion is impossible.
