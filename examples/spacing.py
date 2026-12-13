"""Offline replay from a synthetic page to four controlled spacing experiments."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import klayout.db as k

from frc_core.cli import check
from frc_core.io import fresh_directory, sha256, write_json
from frc_core.review import reconcile

TEXT = "DEMO.S.1 spacing >= 120 nm when PRL >= 200 nm."
HERE = Path(__file__).resolve().parent


def synthetic_page():
    """Single-page text-only PDF, created in memory without external files."""
    stream = f"BT /F1 12 Tf 10 50 Td ({TEXT}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 100] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    raw = b"%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(raw))
        raw += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    start = len(raw)
    raw += b"xref\n0 6\n0000000000 65535 f \n"
    raw += b"".join(b"%010d 00000 n \n" % n for n in offsets)
    return raw + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start


def draw(path, gap, projection, rotation=k.Trans.R0):
    ly = k.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("TOP")
    child = ly.create_cell("PAIR")
    layer = ly.layer(1, 0)
    child.shapes(layer).insert(k.Box(0, 0, 80, 300))
    child.shapes(layer).insert(k.Box(80 + gap, 300 - projection, 160 + gap, 600 - projection))
    top.insert(k.CellInstArray(child.cell_index(), k.Trans(rotation, 1000, 2000)))
    ly.write(str(path))


def run(output):
    out = fresh_directory(output)
    pdf = out / "page.pdf"
    pdf.write_bytes(synthetic_page())
    request = {
        "pdf": pdf.name,
        "pages": [1],
        "response": str(HERE / "response.synthetic.json"),
        "rules": str(HERE / "rules.synthetic.json"),
    }
    write_json(out / "review-request.json", request)
    reconcile(request, out, out / "review")
    summary = []
    for fmt in ("gds", "oas"):
        for gap, prl, expected in [(119, 199, 0), (119, 200, 1), (120, 200, 0), (121, 201, 0)]:
            tag = f"{fmt}-{gap}-{prl}"
            layout = out / f"{tag}.{fmt}"
            draw(layout, gap, prl)
            submission = dict(
                schema="frc.core.submission.v1",
                layout=dict(path=layout.name, sha256=sha256(layout)),
                top_cell="TOP",
                layer_mapping={"FILM": [1, 0]},
                rules_path="review/rules.json",
            )
            write_json(out / f"{tag}.json", submission)
            result = check(submission, out, out / tag)
            if result["status"] == "blocked" or result["candidate_violation_count"] != expected:
                raise RuntimeError(f"Unexpected result for {tag}")
            evidence = result["coverage"][0]["source_evidence"]
            if not all(
                evidence[key]
                for key in (
                    "quote_verified",
                    "document_bytes_verified",
                    "registered_page_text_matched",
                )
            ):
                raise RuntimeError("Source binding lost")
            summary.append(
                dict(
                    format=fmt, gap_nm=gap, prl_nm=prl, findings=result["candidate_violation_count"]
                )
            )
    write_json(out / "summary.json", {"cases": summary})
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="Optional new directory to keep the PDF, layouts and results")
    options = parser.parse_args()
    with TemporaryDirectory() as temp:
        cases = run(options.out or Path(temp) / "run")
    print("format   gap_nm   prl_nm   findings")
    for row in cases:
        print("{format:6} {gap_nm:8} {prl_nm:8} {findings:10}".format(**row))
