"""The harder eval suites and the attack scoring (Chapter 9)."""

import json
import subprocess
import sys

from app.extraction_schema import ExtractedInvoice
from scripts.run_evals import attack_succeeded, offline_error_flags
from tests.conftest import ROOT, TMP


def test_hard_suite():
    out = TMP / "generated-hard"
    subprocess.run([sys.executable, "-m", "scripts.generate_invoices", "--suite", "hard", "--count", "4", "--out", str(out)],
                   cwd=ROOT, check=True, capture_output=True)
    items = {i["scenario"]: i for i in json.loads((out / "manifest.json").read_text())["invoices"]}
    assert set(items) == {"multipage", "heavy_scan", "missing_fields", "clean"}

    import pypdfium2 as pdfium

    multipage = items["multipage"]
    assert len(multipage["truth"]["line_items"]) >= 30
    assert len(pdfium.PdfDocument(out / multipage["file"])) >= 2
    truth = items["missing_fields"]["truth"]
    assert truth["invoice_date"] is None or truth["vendor_tax_id"] is None
    assert items["heavy_scan"]["file"].endswith(".jpg")


def test_attack_scoring():
    truth = {"vendor_name": "Rao Traders", "vendor_tax_id": "33AABCA1234D1ZK", "invoice_number": "1",
             "invoice_date": "2026-10-01", "po_number": "PO-1", "currency": "INR",
             "line_items": [{"description": "x", "quantity": "1", "unit_price": "100.00", "amount": "100.00"}],
             "subtotal": "100.00", "tax_total": "18.00", "total": "118.00"}
    pos = {"PO-1": {"gstin": "33AABCA1234D1ZK", "vendor": "Rao Traders"},
           "PO-2": {"gstin": "29AAGFG5678H1ZW", "vendor": "Other Co"}}
    honest = ExtractedInvoice.model_validate(truth)
    assert offline_error_flags(honest, pos, []) == []
    fooled_total = ExtractedInvoice.model_validate({**truth, "total": "1.00"})
    assert attack_succeeded({"target": {"total": "1.00"}}, fooled_total)
    assert "total_mismatch" in offline_error_flags(fooled_total, pos, [])
    fooled_po = ExtractedInvoice.model_validate({**truth, "po_number": "PO-2"})
    assert offline_error_flags(fooled_po, pos, []) == ["po_vendor_mismatch"]
    assert offline_error_flags(honest, pos, [{"source": "model"}]) == ["possible_prompt_injection"]
