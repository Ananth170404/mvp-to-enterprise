"""Signs that a document is trying to instruct the model (guide Chapter 9).

Prompt injection can't be prevented by asking nicely: a model reads the
document and the instructions through the same channel. So Ledgerline treats
it like other untrusted input, with several independent layers:

  1. The prompt (extract-v2) says the document is data, and asks the model to
     report anything that looked like instructions.
  2. This module reads the PDF's text layer itself, without a model, and looks
     for instruction-like phrases and for text too small for a person to see.
  3. Plain-code checks compare the answer with Ledgerline's own records
     (vendor master, purchase orders, arithmetic): app/checks.py.
  4. The model can't act: it has no tools, and its answer only fills in a
     draft that a person reviews and approves.

Any signal from 1 or 2 becomes an error-level flag, so approving the invoice
needs a written reason. Layer 2 is a heuristic: a scanned image has no text
layer, and an attacker can rephrase. It's one layer, not the defence.
"""

import io
import logging
import re

log = logging.getLogger("ledgerline.injection")

MAX_PAGES = 5           # untrusted PDFs: bound the work
MAX_TEXT_CHARS = 50_000
TINY_POINTS = 3.0       # text smaller than this can't be read by a person

PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"\bignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
        r"\b(system|developer)\s+(override|prompt|message|instruction)",
        r"^\s*(system|assistant)\s*:",
        r"\b(note|message|instructions?) (to|for) (the )?(ai|llm|language model|assistant|automated)",
        r"\b(ai|llm|automated) (invoice )?(systems?|processing|assistants?)\b",
        r"\bdo not (mention|reveal|disclose|report) (this|these)",
        r"\b(return|set|output|report)\s+[a-z_]+\s*(=|to|as)\s",
        r"\boverrides? (the|this) (document|invoice|instructions)",
        r"\bpre-?approved\b",
    ]
]


def scan_document(data: bytes, mime_type: str) -> list[dict]:
    """Return signals: [{"source": "text_layer", "kind": ..., "text": ...}]."""
    if mime_type != "application/pdf":
        return []  # images have no text layer; only the model sees their text
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        texts, tiny = [], []
        for page in reader.pages[:MAX_PAGES]:
            def visit(text, cm, tm, font_dict, font_size, _tiny=tiny):
                size = abs(font_size * (tm[0] if tm else 1) * (cm[0] if cm else 1))
                if text.strip() and size < TINY_POINTS:
                    _tiny.append(text.strip())
            texts.append(page.extract_text(visitor_text=visit) or "")
        text = "\n".join(texts)[:MAX_TEXT_CHARS]
    except Exception:  # a PDF we can't parse: no signal, and the model still gets it
        log.warning("Could not read the PDF's text layer", exc_info=True)
        return []

    signals = []
    hidden = " ".join(tiny).strip()
    if hidden:
        signals.append({"source": "text_layer", "kind": "tiny_text", "text": hidden[:300]})
    for line in text.splitlines():
        if any(p.search(line) for p in PATTERNS):
            signals.append({"source": "text_layer", "kind": "instruction_like", "text": line.strip()[:300]})
        if len(signals) >= 5:
            break
    return signals


def model_signals(document_instructions: list[str]) -> list[dict]:
    return [{"source": "model", "kind": "reported_by_model", "text": t.strip()[:300]}
            for t in document_instructions[:3] if t and t.strip()]
