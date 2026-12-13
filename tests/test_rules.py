import hashlib
import tempfile
import unittest
from pathlib import Path

from frc_core.geometry_runtime import example_program
from frc_core.rules import compile_rules


def rule(**changes):
    row = {
        "rule_id": "DEMO.A.1",
        "occurrence_id": "synthetic-area-rule",
        "quantity": "area",
        "targets": ["FILM"],
        "constraint": {"operator": ">=", "value": "0.20", "unit": "um2"},
        "conditions": [],
        "exceptions": [],
        "unknown": [],
        "source": {"kind": "synthetic", "text": "Synthetic area >= 0.20 um2; not a process rule."},
    }
    row.update(changes)
    return row


def plan(row, **extra):
    return compile_rules(dict({"schema": "frc.core.rules.v1", "rules": [row]}, **extra))


class RuleCompilerTests(unittest.TestCase):
    def blocked(self, row, **extra):
        result = plan(row, **extra)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["blocked_requirements"], 1)
        self.assertEqual(result["coverage"][0]["state"], "blocked")
        self.assertEqual(result["programs"], [])
        self.assertIs(result["whole_design_signoff"], False)
        return result

    def test_area_exact_conversion(self):
        result = plan(rule())
        self.assertEqual(result["programs"][0]["threshold"], 200000)
        self.assertEqual(result["coverage"][0]["program_indices"], [0])
        self.assertIs(result["all_declared_requirements_compiled"], True)
        self.assertIs(result["semantics_approval_created"], False)

    def test_width_and_spacing_units(self):
        for quantity in ("width", "spacing"):
            result = plan(
                rule(
                    quantity=quantity, constraint={"operator": ">=", "value": "0.120", "unit": "um"}
                )
            )
            self.assertEqual(result["programs"][0]["threshold"], 120)

    def test_zero_nan_bool_negative_float_and_off_grid_rejected(self):
        for value in (
            "0",
            "NaN",
            "Infinity",
            "-0.1",
            "0.0000001",
            True,
            0.20,
            "1e999999",
            "1000000.000000000000000000001",
        ):
            with self.subTest(value=value):
                self.blocked(rule(constraint={"operator": ">=", "value": value, "unit": "um2"}))

    def test_dimension_mismatch_and_unknown_units(self):
        for unit in ("nm", "V", "percent", "μm²"):
            self.blocked(rule(constraint={"operator": ">=", "value": "0.20", "unit": unit}))

    def test_unsupported_operator(self):
        self.blocked(rule(constraint={"operator": ">", "value": "0.20", "unit": "um2"}))

    def test_prl_strict_and_inclusive_transformation(self):
        for operator, expected in ((">", 200), (">=", 199)):
            result = plan(
                rule(
                    quantity="spacing",
                    constraint={"operator": ">=", "value": "120", "unit": "nm"},
                    conditions=[
                        {"quantity": "PRL", "operator": operator, "value": "0.200", "unit": "um"}
                    ],
                )
            )
            program = result["programs"][0]
            self.assertEqual(program["prl_gt_nm"], expected)
            for observation in (199, 200, 201):
                original = observation >= 200 if operator == ">=" else observation > 200
                self.assertEqual(observation > expected, original)
            if operator == ">=":
                self.assertEqual(
                    program["condition_endpoint_transform"]["required_coordinate_grid_nm"], 1
                )

    def test_negative_and_off_grid_prl_blocked(self):
        for value in ("-0.25", "0.0005"):
            self.blocked(
                rule(
                    quantity="spacing",
                    constraint={"operator": ">=", "value": "120", "unit": "nm"},
                    conditions=[{"quantity": "PRL", "operator": ">", "value": value, "unit": "um"}],
                )
            )

    def test_unsupported_conditions_and_exceptions_are_not_ignored(self):
        self.blocked(
            rule(conditions=[{"quantity": "voltage", "operator": ">", "value": "1", "unit": "V"}])
        )
        self.blocked(rule(exceptions=["REGION_X"]))
        self.blocked(rule(unknown=["material islands unresolved"]))

    def test_document_unknown_blocks_every_item(self):
        self.blocked(rule(), unknown=["shared table header ambiguous"])

    def test_interaction_prohibition(self):
        result = plan(
            rule(
                quantity="interaction",
                targets=["AA", "FILM"],
                constraint={"operator": "forbid", "value": None, "unit": None},
            )
        )
        self.assertEqual(result["programs"][0]["operation"], "interaction")
        self.assertIsNone(result["programs"][0]["threshold"])
        self.blocked(
            rule(
                quantity="interaction",
                targets=["FILM"],
                constraint={"operator": "forbid", "value": None, "unit": None},
            )
        )

    def test_source_quote_and_unit_witness(self):
        source = {
            "kind": "page_text",
            "text": "Demo source: AREA >= 0.20 um2.",
            "quote": "AREA >= 0.20 um2",
            "page": 2,
            "document_sha256": "a" * 64,
        }
        result = plan(rule(source=source))
        evidence = result["coverage"][0]["source_evidence"]
        self.assertTrue(evidence["quote_verified"])
        self.assertFalse(evidence["document_bytes_verified"])
        self.blocked(rule(source=dict(source, quote="not in source")))
        self.blocked(rule(source=dict(source, document_sha256="wrong")))
        self.blocked(rule(source=dict(source, page=True)))
        self.blocked(rule(source=dict(source, text="Area >= 0.21 um2", quote="Area >= 0.21 um2")))

    def test_source_document_and_page_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "source.txt"
            path.write_text("AREA >= 0.20 um2")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            source = {
                "kind": "manual_text",
                "text": path.read_text(),
                "quote": path.read_text(),
                "page": 1,
                "document_sha256": sha,
            }
            documents = {sha: {"path": str(path), "pages": [{"page": 1, "text": path.read_text()}]}}
            result = plan(rule(source=source), source_documents=documents)
            evidence = result["coverage"][0]["source_evidence"]
            self.assertTrue(evidence["document_bytes_verified"])
            self.assertTrue(evidence["registered_page_text_matched"])
            path.write_text("changed")
            self.blocked(rule(source=source), source_documents=documents)

    def test_image_label_is_not_verified_text(self):
        self.blocked(
            rule(
                source={
                    "kind": "image_label",
                    "text": "AREA >= 0.20 um2",
                    "quote": "AREA >= 0.20 um2",
                    "page": 1,
                    "document_sha256": "a" * 64,
                }
            )
        )

    def test_partial_plan_retains_every_item(self):
        first = rule()
        second = rule(rule_id="DEMO.UNKNOWN", occurrence_id="unknown", quantity="antenna")
        result = compile_rules({"schema": "frc.core.rules.v1", "rules": [first, second]})
        self.assertEqual(len(result["coverage"]), 2)
        self.assertEqual(len(result["programs"]), 1)
        self.assertEqual(result["blocked_requirements"], 1)
        self.assertFalse(result["all_declared_requirements_compiled"])

    def test_duplicates_and_empty_document_rejected(self):
        with self.assertRaises(ValueError):
            compile_rules({"schema": "frc.core.rules.v1", "rules": [rule(), rule()]})
        with self.assertRaises(ValueError):
            compile_rules({"schema": "frc.core.rules.v1", "rules": []})

    def test_explicit_program_local_validation(self):
        result = compile_rules({"schema": "frc.core.programs.v1", "programs": [example_program()]})
        self.assertEqual(result["blocked_requirements"], 0)
        self.assertEqual(result["coverage"][0]["state"], "locally_validated_explicit_program")

    def test_explicit_legacy_metadata_is_not_upgraded(self):
        p = dict(example_program(), source={"physical_page": 100, "literal_row": ["DEMO", "area"]})
        result = compile_rules({"schema": "frc.core.programs.v1", "programs": [p]})
        self.assertFalse(result["coverage"][0]["source_evidence"]["quote_verified"])
        self.assertFalse(result["process_qualified"])

    def test_invalid_explicit_program_not_skipped(self):
        p = dict(example_program(), operation="no_backend")
        result = compile_rules({"schema": "frc.core.programs.v1", "programs": [p]})
        self.assertEqual(result["blocked_requirements"], 1)
        self.assertEqual(result["programs"], [])

    def test_compiled_prl_condition_on_actual_layout(self):
        import klayout.db as k

        from frc_core.geometry_runtime import check_programs

        for overlap in (199, 200, 201):
            with tempfile.TemporaryDirectory() as folder:
                ly = k.Layout()
                ly.dbu = 0.001
                top = ly.create_cell("TOP")
                top.shapes(ly.layer(1, 0)).insert(k.Box(0, 0, 140, 480))
                top.shapes(ly.layer(1, 0)).insert(k.Box(259, 480 - overlap, 399, 960 - overlap))
                path = Path(folder) / "prl.gds"
                ly.write(str(path))
                result = plan(
                    rule(
                        quantity="spacing",
                        constraint={"operator": ">=", "value": "120", "unit": "nm"},
                        conditions=[
                            {"quantity": "PRL", "operator": ">=", "value": "200", "unit": "nm"}
                        ],
                    )
                )
                checked = check_programs(path, "TOP", {"FILM": [1, 0]}, result["programs"])
                self.assertEqual(checked["programs_failed"], 0)
                self.assertEqual(checked["candidate_violation_count"], int(overlap >= 200))


if __name__ == "__main__":
    unittest.main()
