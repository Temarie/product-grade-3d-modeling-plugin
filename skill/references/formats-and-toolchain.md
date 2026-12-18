# Formats and Toolchain

## Preferred Deliverables

| Need | Primary format | Notes |
|---|---|---|
| Editable mechanical master | Native CAD + STEP | Preserve exact geometry and assemblies |
| Print project | 3MF | Units, components, colors, metadata, slicer settings |
| Broad print compatibility | Binary STL | Tessellated geometry only; no units/colors |
| Textured visualization | OBJ/MTL or glTF | Not a precision mechanical master |
| 2D fabrication/drawing | DXF/SVG/PDF | Verify scale, line types, fonts, and units |

## Tool Roles

- **OpenSCAD**: deterministic parametric solids and part variants.
- **FreeCAD**: BRep/STEP import, validity, solids, dimensions, drawings, assemblies.
- **Blender**: organic modeling, mesh cleanup, visual comparison, inspection renders.
- **ADMesh**: independent STL statistics and controlled repair copies.
- **Assimp**: independent mesh import check for STL/OBJ and supported formats.
- **PrusaSlicer**: independent print import and G-code smoke test with pinned profile.
- **lib3mf / 3MF validators**: authoritative 3MF object/package validation when
  available; the bundled script supplies a dependency-free baseline.

Probe local tools:

```bash
SKILL_ROOT="${CODEX_HOME:-$HOME/.codex}/skills/product-grade-3d-modeling"
python3 "$SKILL_ROOT/scripts/toolchain_probe.py"
```

## Independent Validation

Use different implementations, not two commands in the same parser. Suggested:

- STL: bundled parser + ADMesh + Assimp + slicer.
- 3MF: bundled ZIP/XML parser + lib3mf/Assimp + slicer.
- STEP: authoring CAD + FreeCAD/OpenCascade in a fresh process.
- OpenSCAD: hard-warning render + STL audit + independent mesh readers.
- Blender mesh: Blender 3D Print checks + independent mesh readers + slicer.

## Official References

- OpenSCAD command line:
  <https://en.wikibooks.org/wiki/OpenSCAD_User_Manual/Using_OpenSCAD_in_a_command_line_environment>
- OpenSCAD manual: <https://openscad.org/documentation.html>
- FreeCAD documentation: <https://www.freecad.org/manual/>
- Blender command line: <https://docs.blender.org/manual/en/latest/advanced/command_line/>
- Blender Python API: <https://docs.blender.org/api/current/>
- PrusaSlicer command line:
  <https://github.com/prusa3d/PrusaSlicer/wiki/Command-Line-Interface>
- ADMesh: <https://github.com/admesh/admesh>
- 3MF Core Specification: <https://3mf.io/spec/core/>
- lib3mf: <https://github.com/3MFConsortium/lib3mf>
- STEP overview (ISO 10303): <https://www.iso.org/standard/63141.html>
- STL format limitations:
  <https://www.loc.gov/preservation/digital/formats/fdd/fdd000504.shtml>

Pin tool versions for a released project when repeatability matters. Record exact
commands and profiles in `validation/`.
