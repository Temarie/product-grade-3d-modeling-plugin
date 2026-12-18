from __future__ import annotations

import json
import stat
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

import validate_3mf as three_mf_module
from validate_3mf import validate_3mf


CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""

RELATIONSHIPS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0"
    Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""

MODEL = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter"
  xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>
          <vertex x="0" y="0" z="0"/>
          <vertex x="10" y="0" z="0"/>
          <vertex x="0" y="10" z="0"/>
          <vertex x="0" y="0" z="10"/>
        </vertices>
        <triangles>
          <triangle v1="0" v2="2" v3="1"/>
          <triangle v1="0" v2="1" v3="3"/>
          <triangle v1="1" v2="2" v3="3"/>
          <triangle v1="2" v2="0" v3="3"/>
        </triangles>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1"/>
  </build>
</model>
"""


def write_3mf(path: Path, model: str = MODEL) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", CONTENT_TYPES)
        package.writestr("_rels/.rels", RELATIONSHIPS)
        package.writestr("3D/3dmodel.model", model)


def write_package(
    path: Path,
    *,
    model: str = MODEL,
    relationships: str | None = RELATIONSHIPS,
    content_types: str | None = CONTENT_TYPES,
    model_name: str = "3D/3dmodel.model",
    extras: tuple[tuple[str | zipfile.ZipInfo, bytes | str], ...] = (),
) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        if content_types is not None:
            package.writestr("[Content_Types].xml", content_types)
        if relationships is not None:
            package.writestr("_rels/.rels", relationships)
        package.writestr(model_name, model)
        for name, payload in extras:
            package.writestr(name, payload)


class Validate3mfTests(unittest.TestCase):
    def test_minimal_model_passes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.3mf"
            write_3mf(path)

            report = validate_3mf(
                path,
                expected_objects=1,
                expected_dimensions_mm=[10.0, 10.0, 10.0],
                dimension_tolerance_mm=0.1,
            )

            self.assertTrue(report["valid"])
            self.assertEqual(report["model"]["unit"], "millimeter")
            self.assertEqual(report["model"]["objects"], 1)
            self.assertEqual(report["model"]["build_items"], 1)
            self.assertEqual(report["model"]["dimensions_mm"], [10.0, 10.0, 10.0])

    def test_missing_build_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing-build.3mf"
            write_3mf(path, MODEL.replace("<build>", "<!--").replace("</build>", "-->"))

            report = validate_3mf(path)

            self.assertFalse(report["valid"])
            self.assertIn("build_missing_or_empty", report["failures"])

    def test_invalid_triangle_reference_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad-index.3mf"
            write_3mf(path, MODEL.replace('v3="3"', 'v3="99"', 1))

            report = validate_3mf(path)

            self.assertFalse(report["valid"])
            self.assertIn("triangle_vertex_out_of_range:object=1", report["failures"])

    def test_unsafe_package_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unsafe.3mf"
            write_3mf(path)
            with zipfile.ZipFile(path, "a") as package:
                package.writestr("../escape.xml", "<unsafe/>")

            report = validate_3mf(path)

            self.assertFalse(report["valid"])
            self.assertIn("unsafe_archive_path:../escape.xml", report["failures"])

    def test_open_mesh_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "open.3mf"
            model = MODEL.replace(
                '<triangle v1="2" v2="0" v3="3"/>',
                "",
            )
            write_3mf(path, model)
            report = validate_3mf(path)

        self.assertFalse(report["valid"])
        self.assertIn("build_mesh:boundary_edges", report["failures"])

    def test_invalid_component_transform_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad-transform.3mf"
            component_model = MODEL.replace(
                """<object id="1" type="model">
      <mesh>""",
                """<object id="2" type="model">
      <components>
        <component objectid="1" transform="1 0 0"/>
      </components>
    </object>
    <object id="1" type="model">
      <mesh>""",
            ).replace('<item objectid="1"/>', '<item objectid="2"/>')
            write_3mf(path, component_model)
            report = validate_3mf(path)

        self.assertFalse(report["valid"])
        self.assertTrue(
            any(
                failure.startswith("invalid_component_transform:object=2")
                for failure in report["failures"]
            )
        )

    def test_component_and_material_contracts_are_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.3mf"
            write_3mf(path)
            report = validate_3mf(
                path,
                expected_build_items=2,
                minimum_resource_count=1,
            )

        self.assertFalse(report["valid"])
        self.assertIn("build_item_count_mismatch", report["failures"])
        self.assertIn("material_resource_count_below_minimum", report["failures"])

    def test_xml_entity_declarations_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "entity.3mf"
            model = MODEL.replace(
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<!DOCTYPE model [<!ENTITY x "bad">]>',
            )
            write_3mf(path, model)
            report = validate_3mf(path)

        self.assertFalse(report["valid"])
        self.assertIn(
            "xml_dtd_or_entity_forbidden:3D/3dmodel.model",
            report["failures"],
        )


class ThreeMfArchiveCoverageTests(unittest.TestCase):
    def test_helpers_transform_and_xml_reading(self) -> None:
        identity = three_mf_module._parse_transform(None)
        translated = three_mf_module._parse_transform(
            "1 0 0 0 1 0 0 0 1 5 6 7"
        )
        self.assertEqual(
            three_mf_module._transform_point((1, 2, 3), translated),
            (6.0, 8.0, 10.0),
        )
        self.assertEqual(
            three_mf_module._compose_transform(identity, translated),
            translated,
        )
        with self.assertRaisesRegex(ValueError, "12"):
            three_mf_module._parse_transform("1 0")
        with self.assertRaisesRegex(ValueError, "non_finite"):
            three_mf_module._parse_transform("nan 0 0 0 1 0 0 0 1 0 0 0")

        failures: list[str] = []

        class MissingPackage:
            def getinfo(self, _name):
                raise KeyError("missing")

        self.assertIsNone(
            three_mf_module._read_xml_part(
                MissingPackage(),
                "missing.xml",
                failures,
            )
        )
        self.assertEqual(failures, ["xml_part_unreadable:missing.xml"])

    def test_duplicate_unsafe_and_symlink_entries_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unsafe.3mf"
            link = zipfile.ZipInfo("linked.model")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                write_package(
                    path,
                    extras=(
                        ("../escape.xml", "<unsafe/>"),
                        ("duplicate.txt", "one"),
                        ("duplicate.txt", "two"),
                        (link, "target.model"),
                    ),
                )
            report = three_mf_module.validate_3mf(path)

        self.assertIn("duplicate_archive_entry", report["failures"])
        self.assertIn("unsafe_archive_path:../escape.xml", report["failures"])
        self.assertIn("archive_symlink_not_allowed:linked.model", report["failures"])

    def test_archive_preflight_limits_short_circuit_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "large.3mf"
            write_package(path, extras=(("payload.bin", b"0" * 2000),))
            with (
                patch.object(three_mf_module, "MAX_3MF_ENTRIES", 1),
                patch.object(three_mf_module, "MAX_3MF_ENTRY_BYTES", 32),
                patch.object(three_mf_module, "MAX_3MF_TOTAL_BYTES", 64),
                patch.object(three_mf_module, "MAX_3MF_COMPRESSION_RATIO", 2),
            ):
                report = three_mf_module.validate_3mf(path)

        self.assertIn("archive_entry_limit_exceeded", report["failures"])
        self.assertIn("archive_total_size_limit_exceeded", report["failures"])
        self.assertTrue(
            any(
                failure.startswith("archive_entry_too_large:")
                for failure in report["failures"]
            ),
            report["failures"],
        )
        self.assertTrue(
            any(
                failure.startswith("suspicious_compression_ratio:")
                for failure in report["failures"]
            ),
            report["failures"],
        )
        self.assertEqual(report["model"]["objects"], 0)

    def test_relationship_and_model_discovery_failures(self) -> None:
        unrelated_relationships = """<Relationships>
          <Other/>
          <Relationship Type="metadata" Target="/meta.xml"/>
        </Relationships>"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            malformed = root / "malformed.3mf"
            write_package(malformed, relationships="<Relationships>")
            malformed_report = three_mf_module.validate_3mf(malformed)

            fallback = root / "fallback.3mf"
            write_package(fallback, relationships=unrelated_relationships)
            fallback_report = three_mf_module.validate_3mf(fallback)

            ambiguous = root / "ambiguous.3mf"
            write_package(
                ambiguous,
                relationships=None,
                content_types=None,
                extras=(("other.model", MODEL),),
            )
            ambiguous_report = three_mf_module.validate_3mf(ambiguous)

        self.assertIn("relationships_xml_invalid", malformed_report["failures"])
        self.assertIn("model_part_not_found", malformed_report["failures"])
        self.assertNotIn("model_part_not_found", fallback_report["failures"])
        self.assertIn(
            "required_package_part_missing:[Content_Types].xml",
            ambiguous_report["failures"],
        )
        self.assertIn("model_part_not_found", ambiguous_report["failures"])

    def test_xml_size_dtd_and_invalid_model_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            too_large = root / "large-xml.3mf"
            write_3mf(too_large)
            with patch.object(three_mf_module, "MAX_3MF_XML_BYTES", 10):
                large_report = three_mf_module.validate_3mf(too_large)

            invalid = root / "invalid-xml.3mf"
            write_package(invalid, model="<model>")
            invalid_report = three_mf_module.validate_3mf(invalid)

        self.assertTrue(
            any(
                failure.startswith("xml_part_too_large:")
                for failure in large_report["failures"]
            ),
            large_report["failures"],
        )
        self.assertIn("model_part_not_found", large_report["failures"])
        self.assertIn("model_xml_invalid", invalid_report["failures"])


class ThreeMfGeometryCoverageTests(unittest.TestCase):
    def test_component_expansion_transform_and_dimensions(self) -> None:
        component_model = MODEL.replace(
            '<object id="1" type="model">',
            """<object id="2" type="model">
      <components>
        <component objectid="1" transform="2 0 0 0 2 0 0 0 2 5 6 7"/>
      </components>
    </object>
    <object id="1" type="model">""",
        ).replace('<item objectid="1"/>', '<item objectid="2"/>')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "components.3mf"
            write_3mf(path, component_model)
            report = three_mf_module.validate_3mf(
                path,
                expected_objects=2,
                expected_build_items=1,
                expected_dimensions_mm=[20, 20, 20],
            )

        self.assertTrue(report["valid"], report["failures"])
        self.assertEqual(report["model"]["dimensions_mm"], [20.0, 20.0, 20.0])

    def test_resource_and_object_shape_contracts(self) -> None:
        malformed = """<model unit="parsec"
          xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
          <resources>
            <basematerials id="5"/>
            <colorgroup id="5"/>
            <texture2dgroup/>
            <object id="5"><mesh/><components/></object>
            <object id="2"/>
            <object id="3"><components>
              <component objectid="99" transform="1 0 0"/>
            </components></object>
            <object id="4"><components/></object>
          </resources>
          <build>
            <item objectid="404"/>
            <item objectid="3" transform="nan 0 0 0 1 0 0 0 1 0 0 0"/>
          </build>
        </model>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contracts.3mf"
            write_3mf(path, malformed)
            report = three_mf_module.validate_3mf(path)

        failures = report["failures"]
        self.assertIn("unsupported_unit:parsec", failures)
        self.assertIn("unit_not_millimeter:parsec", failures)
        self.assertIn("invalid_or_duplicate_resource_id:5", failures)
        self.assertIn("invalid_or_duplicate_resource_id:", failures)
        self.assertIn("invalid_or_duplicate_object_id:5", failures)
        self.assertIn("object_has_mesh_and_components:5", failures)
        self.assertIn("object_has_no_mesh_or_components:2", failures)
        self.assertTrue(
            any(item.startswith("invalid_component_transform:object=3") for item in failures),
            failures,
        )
        self.assertIn("components_missing:object=3", failures)
        self.assertIn("components_missing:object=4", failures)
        self.assertIn("build_references_unknown_object:404", failures)

    def test_vertex_and_triangle_failures(self) -> None:
        malformed = MODEL.replace(
            '<vertex x="0" y="0" z="0"/>',
            '<vertex x="bad" y="0" z="0"/><vertex x="nan" y="0" z="0"/>',
        ).replace(
            "<triangles>",
            """<triangles>
          <triangle v1="0" v2="1"/>
          <triangle v1="0" v2="0" v3="1"/>
          <triangle v1="0" v2="1" v3="2" pid="404"/>
          <triangle v1="0" v2="1" v3="2" p1="0"/>""",
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad-mesh.3mf"
            write_3mf(path, malformed)
            report = three_mf_module.validate_3mf(path)

        failures = report["failures"]
        self.assertIn("invalid_vertex_coordinate:object=1", failures)
        self.assertIn("non_finite_vertex_coordinate:object=1", failures)
        self.assertIn("invalid_triangle_index:object=1", failures)
        self.assertIn("degenerate_triangle_index:object=1", failures)
        self.assertIn(
            "triangle_references_unknown_resource:object=1:pid=404",
            failures,
        )
        self.assertIn("triangle_property_without_resource:object=1", failures)

    def test_missing_mesh_data_component_cycle_and_unknown_component(self) -> None:
        missing_mesh = """<model unit="millimeter"
          xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
          <resources>
            <object id="1"><mesh><vertices/><triangles/></mesh></object>
          </resources><build><item objectid="1"/></build>
        </model>"""
        cycle = """<model unit="millimeter"
          xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
          <resources>
            <object id="1"><components><component objectid="2"/></components></object>
            <object id="2"><components><component objectid="1"/></components></object>
            <object id="3"><components><component objectid="99"/></components></object>
          </resources><build><item objectid="1"/></build>
        </model>"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing_path = root / "missing-mesh.3mf"
            write_3mf(missing_path, missing_mesh)
            missing_report = three_mf_module.validate_3mf(missing_path)
            cycle_path = root / "cycle.3mf"
            write_3mf(cycle_path, cycle)
            cycle_report = three_mf_module.validate_3mf(cycle_path)

        self.assertIn("mesh_vertices_missing:object=1", missing_report["failures"])
        self.assertIn("mesh_triangles_missing:object=1", missing_report["failures"])
        self.assertIn("build_contains_no_geometry", missing_report["failures"])
        self.assertIn("component_cycle:1", cycle_report["failures"])
        self.assertIn(
            "component_references_unknown_object:object=3:target=99",
            cycle_report["failures"],
        )

    def test_object_vertex_and_triangle_limits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "limits.3mf"
            write_3mf(path)
            with (
                patch.object(three_mf_module, "MAX_3MF_OBJECTS", 0),
                patch.object(three_mf_module, "MAX_3MF_VERTICES", 1),
                patch.object(three_mf_module, "MAX_3MF_TRIANGLES", 1),
            ):
                object_report = three_mf_module.validate_3mf(path)
            with (
                patch.object(three_mf_module, "MAX_3MF_OBJECTS", 10),
                patch.object(three_mf_module, "MAX_3MF_VERTICES", 1),
                patch.object(three_mf_module, "MAX_3MF_TRIANGLES", 1),
            ):
                geometry_report = three_mf_module.validate_3mf(path)

        self.assertIn("object_limit_exceeded", object_report["failures"])
        self.assertIn("vertex_limit_exceeded", geometry_report["failures"])
        self.assertIn("triangle_limit_exceeded", geometry_report["failures"])

    def test_expected_contract_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.3mf"
            write_3mf(path)
            counts = three_mf_module.validate_3mf(
                path,
                expected_objects=2,
                expected_build_items=2,
                minimum_resource_count=1,
            )
            invalid_types = three_mf_module.validate_3mf(
                path,
                expected_build_items="bad",
                minimum_resource_count="bad",
                expected_dimensions_mm=["bad", 10, 10],
            )
            invalid_ranges = three_mf_module.validate_3mf(
                path,
                expected_build_items=-1,
                minimum_resource_count=-1,
                expected_dimensions_mm=[float("nan"), 10, 10],
                dimension_tolerance_mm=float("nan"),
            )
            with self.assertRaisesRegex(ValueError, "exactly three"):
                three_mf_module.validate_3mf(
                    path,
                    expected_dimensions_mm=[1, 2],
                )

        self.assertIn("object_count_mismatch", counts["failures"])
        self.assertIn("build_item_count_mismatch", counts["failures"])
        self.assertIn("material_resource_count_below_minimum", counts["failures"])
        self.assertIn("invalid_expected_build_items", invalid_types["failures"])
        self.assertIn("invalid_minimum_resource_count", invalid_types["failures"])
        self.assertIn("invalid_expected_dimensions", invalid_types["failures"])
        self.assertIn("invalid_expected_build_items", invalid_ranges["failures"])
        self.assertIn("invalid_minimum_resource_count", invalid_ranges["failures"])
        self.assertIn("invalid_expected_dimensions", invalid_ranges["failures"])
        self.assertIn("invalid_dimension_tolerance", invalid_ranges["failures"])


if __name__ == "__main__":
    unittest.main()
