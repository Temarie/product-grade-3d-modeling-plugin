# Verification Gates

Run every applicable gate. After any source, export, repair, scale, orientation,
or packaging change, restart from G0. A release candidate requires two
consecutive complete digital passes with identical contracts.

Each manual G0/G1/G4/G5/drawing/visual decision must have a
`review-evidence.template.json` record whose artifact hashes match the current
files. A stale screenshot, drawing, or approval is a failed gate.

## Release Gates

- **G0 Requirements**: evidence ledger, units, revision, critical dimensions,
  interfaces, process, deliverables, and unresolved risks are recorded.
- **G1 Master Model**: editable source opens, rebuilds without errors, and has no
  accidental hidden/exported geometry.
- **G2 Geometry**: solids/meshes are nonempty, finite, manifold where required,
  correctly oriented, and free of degenerate/duplicate faces.
- **G3 Dimensions**: overall and critical dimensions satisfy the project spec.
- **G4 Assembly**: interference, insertion/removal, motion, cable routing, button
  travel, and service access are checked.
- **G5 DFM**: walls, features, overhangs, supports, anisotropy, fasteners,
  orientation, and first layer are acceptable.
- **G6 Export**: units, origin, transforms, names, components, colors, and revision
  survive export.
- **G7 Reimport**: exported files reopen in the authoring tool or a fresh process.
- **G8 Independent Readers**: use at least two independent readers when possible.
- **G9 Slicer Smoke**: pinned slicer/profile produces layers and no fatal warning.
- **G10 Package**: safe paths, complete file set, hashes, RSA-SHA256 signature,
  ZIP integrity, extraction, and complete post-extraction reruns pass.
- **G11 Physical**: fit coupon or first article is measured and documented.

## QA Checklist Q01-Q34

1. Source syntax/build.
2. Named parameters and assertions.
3. Units and coordinate system.
4. Nonempty output.
5. Non-manifold edges.
6. Boundary edges.
7. Normal direction/winding.
8. Degenerate faces.
9. Duplicate faces.
10. Self-intersection.
11. Connected component count.
12. Accidental overlaps or internal shells.
13. Minimum wall thickness.
14. Minimum printable features.
15. Hole/slot dimensions.
16. Fit clearances and tolerances.
17. Static interference.
18. Motion and insertion/removal paths.
19. Screws, bosses, inserts, and tool access.
20. Displays, buttons, connectors, cables, and heat.
21. Covers, access panels, and serviceability.
22. Print orientation and anisotropy.
23. STL compatibility.
24. 3MF package, units, components, and resources.
25. STEP validity and solids.
26. Cross-format dimensions and part count.
27. Colors/material boundaries.
28. Slicer import and G-code generation.
29. First-layer islands/support traps.
30. Archive path safety.
31. Archive completeness.
32. Extracted file hashes.
33. Reopen/revalidate extracted files.
34. Inspection renders match drawings and intended appearance.

## Automated Commands

```bash
SKILL_ROOT="${CODEX_HOME:-$HOME/.codex}/skills/product-grade-3d-modeling"
python3 "$SKILL_ROOT/scripts/mesh_audit.py" part.stl
python3 "$SKILL_ROOT/scripts/validate_3mf.py" project.3mf
python3 "$SKILL_ROOT/scripts/release_gate.py" delivery delivery/project-spec.json
python3 "$SKILL_ROOT/scripts/independent_open_check.py" part.stl
python3 "$SKILL_ROOT/scripts/slice_smoke_test.py" part.3mf printer-profile.ini
python3 "$SKILL_ROOT/scripts/product_release.py" \
  delivery delivery/project-spec.json release.zip \
  --signing-private-key release-private.pem \
  --trusted-public-key release-public.pem \
  --trusted-physical-public-key inspector-public.pem
python3 "$SKILL_ROOT/scripts/run_tests.py"
```

Treat automated checks as minimum gates. They do not replace visual inspection,
CAD feature review, assembly reasoning, or physical tests. A standalone physical
check produces `PHYSICAL_EVIDENCE_PASS`; only a signed and fully reopened release
may claim `PHYSICAL_VALIDATED`.

Physical evidence requires a detached inspector signature over the exact
attestation JSON and a separately trusted RSA-3072 inspector public key. Release
signing and physical inspection are separate trust roles. Authentication must
pass before any untrusted archive geometry is handed to external CAD readers.
