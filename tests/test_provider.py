"""Offline provider contracts. No credentials, PDK source, or network requests."""

import copy
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frc_core import provider


def request():
    return {
        "allow_external_source_upload": True,
        "provider": {
            "base_url": "https://provider.example/v1",
            "model": "synthetic/test-model",
            "api_key_env": "FRC_TEST_ONLY_KEY",
            "max_tokens": 1024,
            "timeout": 15,
        },
        "pages": [{"page": 1, "text": "SYN.W.1 minimum width >= 10 nm."}],
        "rules": [{"rule_id": "SYN.W.1", "source_text": "minimum width >= 10 nm"}],
    }


def proposal():
    return {
        "proposals": [
            {
                "rule_id": "SYN.W.1",
                "source_pages": [1],
                "source_quotes": [
                    {"page": 1, "kind": "page_text", "quote": "minimum width >= 10 nm"}
                ],
                "interpretation": {
                    "summary": "Synthetic minimum width requirement.",
                    "objects": ["synthetic conductor"],
                    "measurement": "width",
                    "operator": ">=",
                    "value": "10",
                    "unit": "nm",
                    "conditions": [],
                    "exceptions": [],
                    "references": [],
                    "figure_description": None,
                    "table_description": None,
                },
                "unknown": ["Measurement edge selection requires source review."],
            }
        ],
        "unknown": [],
    }


def native(content=None, finish="stop"):
    return json.dumps(
        {
            "model": "synthetic/test-model",
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {
                        "content": json.dumps(content if content is not None else proposal())
                    },
                }
            ],
        }
    ).encode()


def synthetic_pdf():
    """Create a two-page test PDF with no external library or process content."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Resources << /Font << /F1 7 0 R >> >> /Contents 4 0 R >>",
        None,
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >>",
        None,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for page, slot in [(1, 3), (2, 5)]:
        stream = ("BT /F1 12 Tf 10 50 Td (Synthetic source page " + str(page) + ") Tj ET").encode()
        objects[slot] = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    raw = b"%PDF-1.4\n"
    positions = [0]
    for index, value in enumerate(objects, 1):
        positions.append(len(raw))
        raw += str(index).encode() + b" 0 obj\n" + value + b"\nendobj\n"
    start = len(raw)
    raw += b"xref\n0 8\n0000000000 65535 f \n"
    raw += b"".join(
        (str(position).zfill(10) + " 00000 n \n").encode() for position in positions[1:]
    )
    raw += b"trailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n" + str(start).encode() + b"\n%%EOF\n"
    return raw


class FakeResponse:
    def __init__(self, raw, status=200):
        self.raw, self.status = raw, status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.raw[:limit]


class FakeOpener:
    def __init__(self, raw):
        self.raw, self.calls = raw, []

    def open(self, http_request, timeout):
        self.calls.append((http_request, timeout))
        return FakeResponse(self.raw)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"FRC_TEST_ONLY_KEY": "synthetic-not-a-real-key"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def call(self, req=None, raw=None):
        opener = FakeOpener(native() if raw is None else raw)
        with patch.object(provider.urllib.request, "build_opener", return_value=opener):
            result = provider.read_pages(request() if req is None else req)
        return result, opener

    def test_valid_grounded_proposal_and_no_approval(self):
        result, opener = self.call()
        self.assertEqual(result["status"], "source_proposals_ready_for_review")
        self.assertEqual(result["proposals"][0]["unknown"], proposal()["proposals"][0]["unknown"])
        self.assertTrue(result["proposals"][0]["source_quotes"][0]["literal_text_match_verified"])
        self.assertFalse(result["automatic_execution_authorized"])
        self.assertFalse(result["whole_design_signoff"])
        wire = json.loads(opener.calls[0][0].data)
        self.assertIs(wire["stream"], False)
        self.assertEqual(
            opener.calls[0][0].full_url, "https://provider.example/v1/chat/completions"
        )
        self.assertNotIn("synthetic-not-a-real-key", json.dumps(result))
        self.assertEqual(len(result["source_content_sha256"]), 64)

    def test_permission_required_before_network(self):
        for value in [False, None, 1, "true"]:
            req = request()
            req["allow_external_source_upload"] = value
            with patch.object(provider.urllib.request, "build_opener") as network:
                with self.assertRaises(provider.SourceReadError):
                    provider.read_pages(req)
                network.assert_not_called()

    def test_key_only_from_specified_environment(self):
        req = request()
        req["provider"]["api_key_env"] = "FRC_UNSET_TEST_VARIABLE"
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(provider.SourceReadError, "unset"):
                self.call(req)

    def test_duplicate_request_pages_and_rules_rejected(self):
        for field in ("pages", "rules"):
            req = request()
            req[field].append(copy.deepcopy(req[field][0]))
            with self.assertRaises(provider.SourceReadError):
                self.call(req)

    def test_invalid_provider_options_rejected(self):
        for key, value in [
            ("base_url", "http://outside.example/v1"),
            ("base_url", "https://user:secret@example/v1"),
            ("base_url", "https://example/v1?key=hidden"),
            ("max_tokens", True),
            ("timeout", float("inf")),
            ("api_key_env", "bad-name"),
        ]:
            req = request()
            req["provider"][key] = value
            with self.assertRaises(provider.SourceReadError):
                self.call(req)

    def test_missing_rule_proposal_rejected(self):
        answer = proposal()
        answer["proposals"] = []
        with self.assertRaisesRegex(provider.SourceReadError, "omitted"):
            self.call(raw=native(answer))

    def test_extra_or_duplicate_proposal_rejected(self):
        for duplicate in (False, True):
            answer = proposal()
            extra = copy.deepcopy(answer["proposals"][0])
            if not duplicate:
                extra["rule_id"] = "UNREQUESTED"
            answer["proposals"].append(extra)
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=native(answer))

    def test_page_and_quote_bounds_rejected(self):
        for mutate in (
            lambda p: p["source_pages"].append(2),
            lambda p: p["source_quotes"][0].update(page=2),
            lambda p: p["source_quotes"][0].update(quote="fabricated original quote"),
            lambda p: p.update(source_quotes=[]),
        ):
            answer = proposal()
            mutate(answer["proposals"][0])
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=native(answer))

    def test_missing_unknown_and_attempted_approval_rejected(self):
        for mutate in (
            lambda p: p.pop("unknown"),
            lambda p: p.update(approved=True),
            lambda p: p["interpretation"].update(executable_code="print('not executed')"),
        ):
            answer = proposal()
            mutate(answer["proposals"][0])
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=native(answer))

    def test_nonfinite_or_nondecimal_rule_value_rejected(self):
        for value in ("NaN", "Infinity", "unknown", "10 nm"):
            answer = proposal()
            answer["proposals"][0]["interpretation"]["value"] = value
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=native(answer))

    def test_truncated_and_nonfinite_native_json_rejected(self):
        for raw in [
            b'{"choices":',
            b'{"choices":[],"n":NaN}',
            b'{"choices":[],"n":1e999}',
            b'{"choices":[],"choices":[]}',
        ]:
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=raw)

    def test_truncated_and_nonfinite_model_json_rejected(self):
        for content in [
            '{"proposals":',
            '{"proposals":[],"unknown":[],"n":NaN}',
            '{"proposals":[],"unknown":[],"unknown":[]}',
        ]:
            envelope = {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=json.dumps(envelope).encode())

    def test_nonstop_finish_and_wrong_model_rejected(self):
        for finish in ("length", None, "tool_calls"):
            with self.assertRaises(provider.SourceReadError):
                self.call(raw=native(finish=finish))
        envelope = json.loads(native())
        envelope["model"] = "different-model"
        with self.assertRaises(provider.SourceReadError):
            self.call(raw=json.dumps(envelope).encode())

    def test_tool_calls_rejected(self):
        envelope = json.loads(native())
        envelope["choices"][0]["message"]["tool_calls"] = [{"x": "not executed"}]
        with self.assertRaises(provider.SourceReadError):
            self.call(raw=json.dumps(envelope).encode())

    def test_whole_page_candidate_mode_and_empty_result_not_approval(self):
        req = request()
        req.pop("rules")
        result, _ = self.call(req)
        self.assertEqual(result["mode"], "whole_page_candidates")
        result, _ = self.call(
            req, native({"proposals": [], "unknown": ["Review all figures separately."]})
        )
        self.assertEqual(result["status"], "no_candidates_proposed_not_approved")
        self.assertFalse(result["full_manual_semantics_approved"])

    def test_rule_text_evidence_exact_match(self):
        answer = proposal()
        answer["proposals"][0]["source_quotes"][0]["kind"] = "rule_text"
        result, _ = self.call(raw=native(answer))
        self.assertTrue(result["proposals"][0]["source_quotes"][0]["literal_text_match_verified"])
        self.assertEqual(
            result["proposals"][0]["source_quotes"][0]["literal_match_scope"],
            "supplied_rule_text_not_independent_page_verification",
        )

    def test_actual_image_is_uploaded_inline_and_visual_read_is_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            # Minimal test bytes exercise transport only, not visual interpretation.
            path = Path(temp) / "synthetic-page.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic-test")
            req = request()
            req["pages"][0]["image_path"] = str(path)
            answer = proposal()
            answer["proposals"][0]["source_quotes"][0].update(kind="image_label", quote="10 nm")
            result, opener = self.call(req, native(answer))
            quote = result["proposals"][0]["source_quotes"][0]
            self.assertFalse(quote["literal_text_match_verified"])
            self.assertTrue(quote["visual_transcription_review_required"])
            content = json.loads(opener.calls[0][0].data)["messages"][1]["content"]
            self.assertTrue(content[-1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_visual_evidence_without_image_rejected(self):
        answer = proposal()
        answer["proposals"][0]["source_quotes"][0]["kind"] = "image_label"
        with self.assertRaises(provider.SourceReadError):
            self.call(raw=native(answer))

    def test_changed_source_image_during_read_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic-page.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic-test")
            req = request()
            req["pages"][0]["image_path"] = str(path)
            opener = FakeOpener(native())
            old_open = opener.open

            def change_image(http_request, timeout):
                path.write_bytes(b"\x89PNG\r\n\x1a\nchanged-source")
                return old_open(http_request, timeout)

            opener.open = change_image
            with patch.object(provider.urllib.request, "build_opener", return_value=opener):
                with self.assertRaisesRegex(provider.SourceReadError, "changed during"):
                    provider.read_pages(req)

    def test_redirects_refused(self):
        with self.assertRaises(provider.SourceReadError):
            provider._NoRedirect().redirect_request(
                None, None, 302, "redirect", {}, "https://elsewhere.example"
            )

    def test_pdf_page_selection_rejects_invalid_input_without_dependency(self):
        from frc_core.pdf_source import prepare_pdf

        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "synthetic.pdf"
            source.write_bytes(b"%PDF-1.7\n")
            for pages in [[], [0], [True], [1, 1]]:
                with self.assertRaises(ValueError):
                    prepare_pdf(source, Path(temp) / "new-pages", pages)

    @unittest.skipUnless(
        importlib.util.find_spec("pypdfium2") and importlib.util.find_spec("PIL"),
        "PDF rendering extras not installed",
    )
    def test_actual_two_page_pdf_render_text_and_hashes(self):
        from frc_core.pdf_source import prepare_pdf

        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "synthetic.pdf"
            source.write_bytes(synthetic_pdf())
            prepared = prepare_pdf(source, Path(temp) / "selected-pages", [2, 1])
            self.assertEqual(prepared["pdf"]["physical_pages"], 2)
            self.assertEqual(prepared["selected_physical_pages"], [2, 1])
            self.assertIn("Synthetic source page 2", prepared["pages"][0]["text"])
            self.assertTrue(
                Path(prepared["pages"][0]["image_path"])
                .read_bytes()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )
            self.assertEqual(len(prepared["page_assets"][0]["image_sha256"]), 64)
            self.assertFalse(prepared["allow_external_source_upload"])
            self.assertFalse(prepared["source_semantics_approved"])

    @unittest.skipUnless(
        importlib.util.find_spec("pypdfium2") and importlib.util.find_spec("PIL"),
        "PDF rendering extras not installed",
    )
    def test_actual_pdf_out_of_range_and_existing_output_rejected(self):
        from frc_core.pdf_source import prepare_pdf

        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "synthetic.pdf"
            source.write_bytes(synthetic_pdf())
            out = Path(temp) / "pages"
            with self.assertRaises(ValueError):
                prepare_pdf(source, out, [3])
            self.assertFalse(out.exists())
            out.mkdir()
            with self.assertRaises(ValueError):
                prepare_pdf(source, out, [1])


if __name__ == "__main__":
    unittest.main()
