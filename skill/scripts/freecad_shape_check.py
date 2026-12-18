"""Run inside freecadcmd to reopen and inspect STEP/BREP solids."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import FreeCAD as App
import Import
import Part


def _arguments() -> tuple[Path, Path]:
    if "--pass" in sys.argv:
        values = sys.argv[sys.argv.index("--pass") + 1 :]
    else:
        values = sys.argv[1:]
    if len(values) != 2:
        raise SystemExit(
            "usage: freecadcmd freecad_shape_check.py --pass source output"
        )
    return Path(values[0]).resolve(), Path(values[1]).resolve()


def _read_shape(source: Path):
    if source.suffix.lower() in {".step", ".stp"}:
        document = App.newDocument("IndependentOpenCheck")
        Import.insert(str(source), document.Name)
        document.recompute()
        shapes = [
            item.Shape
            for item in document.Objects
            if hasattr(item, "Shape") and not item.Shape.isNull()
        ]
        if not shapes:
            return Part.Shape()
        if len(shapes) == 1:
            return shapes[0]
        return Part.makeCompound(shapes)
    return Part.read(str(source))


def main() -> None:
    source, output = _arguments()
    failures: list[str] = []
    try:
        shape = _read_shape(source)
    except Exception as error:
        report = {
            "valid": False,
            "path": str(source),
            "failures": [f"freecad_import_failed:{type(error).__name__}:{error}"],
        }
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        raise SystemExit(1)

    is_null = shape.isNull()
    if is_null:
        failures.append("shape_is_null")
    if not is_null and not shape.isValid():
        failures.append("shape_is_invalid")
    solids = [] if is_null else list(shape.Solids)
    if not solids:
        failures.append("no_solids")
    volume = 0.0 if is_null else shape.Volume
    if volume <= 0:
        failures.append("non_positive_volume")

    bounds = None if is_null else shape.BoundBox
    report = {
        "valid": not failures,
        "path": str(source),
        "failures": failures,
        "shape": {
            "solids": len(solids),
            "shells": 0 if is_null else len(shape.Shells),
            "faces": 0 if is_null else len(shape.Faces),
            "volume_mm3": volume,
            "dimensions_mm": (
                [0.0, 0.0, 0.0]
                if bounds is None
                else [bounds.XLength, bounds.YLength, bounds.ZLength]
            ),
        },
    }
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if report["valid"] else 1)


main()
