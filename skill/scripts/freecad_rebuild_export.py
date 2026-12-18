"""Run inside freecadcmd to export shape objects from a native FCStd source."""

from __future__ import annotations

import sys
from pathlib import Path

import FreeCAD as App
import Part


def main() -> None:
    values = sys.argv[sys.argv.index("--pass") + 1 :] if "--pass" in sys.argv else []
    if len(values) != 2:
        raise SystemExit(
            "usage: freecadcmd helper.py --pass source.fcstd output.step"
        )
    source, output = (Path(value).resolve() for value in values)
    document = App.openDocument(str(source))
    document.recompute()
    objects = [
        item
        for item in document.Objects
        if hasattr(item, "Shape") and not item.Shape.isNull()
    ]
    if not objects:
        raise SystemExit("no shape objects in FreeCAD source")
    Part.export(objects, str(output))


main()
