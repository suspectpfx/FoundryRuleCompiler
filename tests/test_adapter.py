"""Portable adapter configuration tests; no foundry bytes or live tool needed."""

import copy
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frc_core.adapters import svt_assembly as adapter

SYNTHETIC_REFERENCE = """.subckt SYN_INV I VDD VSS ZN VNW VPW
M0 ZN I VSS VPW toy_nmos l=20n nf=1 nfin=2 mr=1
M1 ZN I VDD VNW toy_pmos l=20n nf=1 nfin=2 mr=1
.ends SYN_INV
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def result():
    devices = []
    for model in ("toy_nmos", "toy_pmos"):
        devices.append(
            {
                "model": model,
                "instance_id": "synthetic-instance",
                "top_gate_geometry": {
                    "hull_nm": [[0, 0], [20, 0], [20, 40], [0, 40]],
                    "holes_nm": [],
                },
                "terminals": {
                    name: {"match": True, "actual_networks": [{"id": "synthetic-" + name}]}
                    for name in "DGSB"
                },
                "parameters": {"L_nm": {"match": True}, "nfin": {"match": True}},
            }
        )
    return {
        "status": "research_completed_no_findings",
        "occurrences": 1,
        "devices": devices,
        "hard_networks": [{"id": "synthetic-network"}],
        "findings": [],
        "all_signal_terminals_match": True,
        "all_actual_body_biases_match": True,
        "all_L_and_nfin_match": True,
    }


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.deck = self.root / "synthetic.lvs"
        self.deck.write_text("SYNTHETIC TEST RECIPE ONLY\n")
        self.cdl = self.root / "synthetic.cdl"
        self.cdl.write_text(SYNTHETIC_REFERENCE)
        self.layout = self.root / "synthetic.gds"
        self.layout.write_bytes(b"TEST ONLY; NATIVE ENGINE MOCKED")
        self.request = {
            "layout_path": str(self.layout),
            "top_cell": "SYNTHETIC_TOP",
            "macro_cell": adapter.MACRO,
            "signal_port_map": {x: x for x in ("I", "VDD", "VSS", "ZN")},
            "body_port_map": {"VNW": "VDD", "VPW": "VSS"},
            "process_profile": {
                "profile": adapter.PROFILE,
                "deck_path": str(self.deck),
                "deck_sha256": sha(self.deck),
                "reference_cdl_path": str(self.cdl),
                "reference_cdl_sha256": sha(self.cdl),
            },
        }

    def call_mocked(self, req=None, native=None):
        with patch.object(adapter, "MATCHED_DECK_SHA256", sha(self.deck)):
            with patch(
                "frc_core.adapters._svt_assembly_engine.run",
                return_value=result() if native is None else native,
            ) as engine:
                return adapter.check(self.request if req is None else req), engine

    def test_unconfigured_is_explicitly_blocked(self):
        answer = adapter.check({})
        self.assertEqual(answer["status"], "blocked")
        self.assertIn("process_profile_not_configured", answer["reason"])
        self.assertFalse(answer["whole_design_signoff"])

    def test_mocked_configuration_is_portable_not_process_approval(self):
        answer, engine = self.call_mocked()
        self.assertEqual(answer["status"], "research_completed_no_findings")
        self.assertTrue(answer["recipe_compatibility_checked"])
        self.assertFalse(answer["process_qualified"])
        self.assertFalse(answer["foundry_reference_equivalence_qualified"])
        self.assertFalse(answer["whole_design_signoff"])
        self.assertEqual(engine.call_args.args[0]["layout_path"], str(self.layout.resolve()))

    def test_correct_self_reported_hash_cannot_pair_unrelated_recipe(self):
        answer = adapter.check(self.request)
        self.assertEqual(answer["status"], "blocked")
        self.assertIn("not paired", answer["reason"])

    def test_wrong_profile_and_macro_are_rejected(self):
        for field in ("profile", "macro_cell"):
            req = copy.deepcopy(self.request)
            if field == "profile":
                req["process_profile"][field] = "OTHER_PROCESS"
            else:
                req[field] = "OTHER_MACRO"
            answer, engine = self.call_mocked(req)
            self.assertEqual(answer["status"], "blocked")
            engine.assert_not_called()

    def test_wrong_input_hashes_are_rejected(self):
        for name in ("deck_sha256", "reference_cdl_sha256"):
            req = copy.deepcopy(self.request)
            req["process_profile"][name] = "0" * 64
            answer, engine = self.call_mocked(req)
            self.assertEqual(answer["status"], "blocked")
            engine.assert_not_called()
        req = copy.deepcopy(self.request)
        req["layout_sha256"] = "0" * 64
        answer, engine = self.call_mocked(req)
        self.assertEqual(answer["status"], "blocked")
        engine.assert_not_called()

    def test_missing_file_and_relative_path_are_rejected(self):
        for value in (str(self.root / "absent.gds"), "relative.gds"):
            req = copy.deepcopy(self.request)
            req["layout_path"] = value
            answer, engine = self.call_mocked(req)
            self.assertEqual(answer["status"], "blocked")
            engine.assert_not_called()

    def test_missing_body_binding_and_caller_approval_are_rejected(self):
        req = copy.deepcopy(self.request)
        del req["body_port_map"]["VPW"]
        answer, engine = self.call_mocked(req)
        self.assertEqual(answer["status"], "blocked")
        engine.assert_not_called()
        req = copy.deepcopy(self.request)
        req["approved"] = True
        answer, engine = self.call_mocked(req)
        self.assertEqual(answer["status"], "blocked")
        engine.assert_not_called()

    def test_bad_reference_model_is_rejected_before_geometry(self):
        self.cdl.write_text(SYNTHETIC_REFERENCE.replace("toy_nmos", "unsupported_model"))
        self.request["process_profile"]["reference_cdl_sha256"] = sha(self.cdl)
        answer, engine = self.call_mocked()
        self.assertEqual(answer["status"], "blocked")
        engine.assert_not_called()

    def test_incomplete_or_failed_native_results_are_blocked(self):
        for mutate in (
            lambda r: r.update(status="complete"),
            lambda r: r.update(devices=[]),
            lambda r: r.update(occurrences=True),
            lambda r: r.update(hard_networks=[]),
            lambda r: r["devices"][0]["terminals"].pop("B"),
            lambda r: r["devices"][0]["terminals"]["B"].update(match="true"),
        ):
            native = result()
            mutate(native)
            answer, _ = self.call_mocked(native=native)
            self.assertEqual(answer["status"], "blocked")

    def test_reported_match_cannot_override_actual_terminal_difference(self):
        native = result()
        native["devices"][0]["terminals"]["B"]["match"] = False
        answer, _ = self.call_mocked(native=native)
        self.assertEqual(answer["status"], "blocked")

    def test_input_change_during_calculation_is_rejected(self):
        def change(*args):
            self.layout.write_bytes(b"CHANGED")
            return result()

        with patch.object(adapter, "MATCHED_DECK_SHA256", sha(self.deck)):
            with patch("frc_core.adapters._svt_assembly_engine.run", side_effect=change):
                answer = adapter.check(self.request)
        self.assertEqual(answer["status"], "blocked")

    @unittest.skipUnless(importlib.util.find_spec("klayout"), "KLayout not installed")
    def test_real_gds_wrong_top_and_grid_are_rejected(self):
        import klayout.db as k

        layout = k.Layout()
        layout.dbu = 0.001
        layout.create_cell("SYNTHETIC_TOP")
        layout.write(str(self.layout))
        req = copy.deepcopy(self.request)
        req["top_cell"] = "MISSING_TOP"
        with patch.object(adapter, "MATCHED_DECK_SHA256", sha(self.deck)):
            answer = adapter.check(req)
        self.assertEqual(answer["status"], "blocked")
        self.assertIn("TOP", answer["reason"])
        layout.dbu = 0.002
        layout.write(str(self.layout))
        with patch.object(adapter, "MATCHED_DECK_SHA256", sha(self.deck)):
            answer = adapter.check(self.request)
        self.assertEqual(answer["status"], "blocked")
        self.assertIn("1 nm grid", answer["reason"])

    @unittest.skipUnless(importlib.util.find_spec("klayout"), "KLayout not installed")
    def test_real_uninterpreted_layer_is_not_silently_skipped(self):
        import klayout.db as k

        layout = k.Layout()
        layout.dbu = 0.001
        top = layout.create_cell("SYNTHETIC_TOP")
        top.shapes(layout.layer(999, 0)).insert(k.Box(0, 0, 100, 100))
        layout.write(str(self.layout))
        with patch.object(adapter, "MATCHED_DECK_SHA256", sha(self.deck)):
            answer = adapter.check(self.request)
        self.assertEqual(answer["status"], "blocked")
        self.assertIn("Uninterpreted geometry", answer["reason"])


if __name__ == "__main__":
    unittest.main()
