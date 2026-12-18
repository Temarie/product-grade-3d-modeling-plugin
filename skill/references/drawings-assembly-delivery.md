# Drawings, Assembly, and Delivery

## Engineering Drawing Set

Create only views that communicate production and inspection:

- Orthographic front, right, top.
- Section through internal interfaces.
- Detail views for holes, snaps, bosses, screens, buttons, connectors, and seams.
- Exploded assembly with item numbers.
- Critical interface drawing or fit coupon.

Dimension from datums. Avoid chained dimensions for critical interfaces. Include
overall envelope, positions, sizes, depths, tolerances, material, finish, color,
quantity, process, units, scale, revision, and inspection method.

## Assembly Documentation

For each step state:

- Part and orientation.
- Required tool/fastener/adhesive.
- Wire/cable route and slack.
- Torque or insertion depth when relevant.
- What must be tested before closing the product.
- How to reopen without damage.

An exploded image is not an assembly plan unless it demonstrates insertion order
and access.

## Visual Verification

Render front, right, top, and isometric views from released geometry:

```bash
SKILL_ROOT="${CODEX_HOME:-$HOME/.codex}/skills/product-grade-3d-modeling"
python3 "$SKILL_ROOT/scripts/render_views.py" part.stl preview/
```

Inspect the generated images with an image-capable agent. Compare silhouette,
openings, seams, labels, color boundaries, and part count against references and
drawings. For assemblies, also render section/exploded views from the CAD source.
The OpenSCAD fallback is geometry-only and may apply a uniform inspection color.
Use a material-preserving Blender/CAD render plus 3MF resource validation when
color or material boundaries are release requirements.

## Delivery Tree

```text
delivery/
  project-spec.json
  PRINT_NOTES.txt
  source/
  step/
  3mf/
  stl/
  drawings/
  preview/
  validation/
```

Use only the directories needed by the project. Use ASCII-safe filenames with
revision identifiers. Keep the archive outside `delivery/`.

## Print-Shop Handoff

State:

- Overall dimensions and “do not scale”.
- Process, material, color reference, finish, quantity.
- Part/color mapping and which files are separate pieces.
- Print orientation and support policy.
- Critical dimensions/tolerances and inspection.
- Whether mesh repair, merging, mirroring, or scaling is prohibited.
- First-article approval requirement.
- Revision and checksum.

Use `assets/PRINT_NOTES.template.txt` and the drawing checklist.

## Release Status

- `BLOCKED`: any digital gate failed or evidence is insufficient.
- `AUTOMATED_CONTRACT_PASS`: individual geometry/spec checks passed; this is not a
  release status.
- `PREPACKAGE_PASS`: the complete repeated validation suite passed and packaging
  is in progress; do not hand off this state.
- `DIGITAL_PASS`: source, exports, independent readers, slicer, signed package,
  and complete post-extraction reruns passed.
- `PHYSICAL_EVIDENCE_PASS`: first-article evidence passed its contract but has
  not yet been bound to an authenticated final release.
- `PHYSICAL_VALIDATED`: the signed final archive includes passing first-article
  evidence and survives complete post-extraction reruns.

Never tell a user a part is guaranteed to fit solely because a digital model opens.
