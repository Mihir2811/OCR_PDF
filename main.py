#!/usr/bin/env python3
"""
PDF Text Extractor - Gradio UI with GOV.UK styling
CPU only, pure pip:
    pip install gradio pymupdf rapidocr onnxruntime
"""
import html
import inspect
import re
import statistics
import sys
from pathlib import Path

INSTALL_MSG = "Missing libraries. Please run:\n    pip install gradio pymupdf rapidocr onnxruntime"

try:
    import gradio as gr
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    import numpy as np
except ImportError:
    print(INSTALL_MSG)
    sys.exit(1)

try:
    from rapidocr import RapidOCR
    NEW_API = True
except ImportError:
    try:
        from rapidocr_onnxruntime import RapidOCR
        NEW_API = False
    except ImportError:
        print(INSTALL_MSG)
        sys.exit(1)

APP_TITLE = "PDF Text Extractor"
MIN_TEXT_CHARS = 30   # page with fewer embedded chars gets OCR'd

# ======================================================================
# Code detection
# ======================================================================
STRONG = [re.compile(p) for p in [
    r'^(public|private|protected)\s+\w',
    r'^(class|interface|enum)\s+\w+.*[{:]$',
    r'^def\s+\w+\s*\(.*\)\s*(->\s*[\w\[\], .]+)?:$',
    r'^import\s+[\w.*]+;$',
    r'^from\s+[\w.]+\s+import\s+.+$',
    r'^import\s+[\w.]+(\s+as\s+\w+)?$',
    r'^#include\b',
    r'System\.out\.print',
    r'console\.log\s*\(',
    r'^print\s*\(.*\)$',
    r'^(if|for|while|switch)\s*\(.*\)\s*\{?$',
    r'^elif\b.*:$',
    r'^(else|try|finally)\s*[:{]$',
    r'^(catch|except)\b.*[:{]$',
    r'^return\b.*;$',
    r'^[{}]\s*;?$',
    r'[;{}]$',
    r'^(int|long|double|float|char|boolean|String|var|let|const|void)\s+\w+\s*(=|\(|;|\[)',
    r'^@\w+',
]]

WEAK = [re.compile(p) for p in [
    r'^[\w.\[\]]+\s*(=|\+=|-=|\*=|/=)\s*\S',
    r'^(//|/\*|\*/|\*\s|# )',
    r'^[\w.]+\(.*\)$',
    r'^(return|break|continue|pass)\b\s*\w*$',
    r'^[\w.]+(\+\+|--);?$',
    r'^\)\s*[{;:]?$',
]]

LANG_RULES = {
    'python': [r'^\s*def\s+\w+\(.*\):', r'^\s*(elif|except)\b', r'^\s*from\s+\S+\s+import',
               r'^\s*import\s+[\w.]+\s*$', r'\bprint\(', r'^\s*(if|for|while|else).*:\s*$',
               r'\bself\b', r'\b(None|True|False)\b'],
    'java': [r'System\.out', r'\bpublic\s+(static\s+)?(class|void|int|String)', r'\bString\[\]',
             r'\bimport\s+java', r'\bnew\s+\w+\(', r'\b(extends|implements)\b'],
    'javascript': [r'console\.log', r'\b(let|const|var)\s+\w+', r'=>', r'\bfunction\b'],
    'cpp': [r'#include', r'std::', r'\bcout\b', r'\bprintf\s*\('],
}


def guess_lang(code: str) -> str:
    best, best_score = '', 0
    for lang, pats in LANG_RULES.items():
        score = sum(len(re.findall(p, code, re.M)) for p in pats)
        if score > best_score:
            best, best_score = lang, score
    return best


def kind_of(text: str) -> str:
    t = text.strip()
    if not t:
        return 'blank'
    if any(p.search(t) for p in STRONG):
        return 'strong'
    if any(p.search(t) for p in WEAK):
        return 'weak'
    return 'text'


def render_code(block, indent_unit):
    real = [l for l in block if l['text'].strip()]
    base = min(l['x0'] for l in real)
    cw = statistics.median((l['x1'] - l['x0']) / max(len(l['text']), 1) for l in real) or 1
    out = []
    for l in block:
        t = l['text'].strip()
        if not t:
            out.append('')
            continue
        cols = round((l['x0'] - base) / cw)
        cols = indent_unit * round(cols / indent_unit)
        out.append(' ' * max(cols, 0) + t)
    return '\n'.join(out).rstrip()


def format_lines(lines, indent_unit) -> str:
    n = len(lines)
    if n == 0:
        return ''
    kinds = [kind_of(l['text']) for l in lines]
    is_code = [k in ('strong', 'weak') for k in kinds]

    def neighbor(i, step):
        j = i + step
        while 0 <= j < n and kinds[j] == 'blank':
            j += step
        return j if 0 <= j < n else None

    # Fill short unrecognised lines (or blanks) sandwiched between code lines
    for i in range(n):
        if kinds[i] in ('text', 'blank'):
            p, nx = neighbor(i, -1), neighbor(i, +1)
            if p is not None and nx is not None and is_code[p] and kinds[nx] in ('strong', 'weak'):
                t = lines[i]['text'].strip()
                if kinds[i] == 'blank' or (len(t) < 70 and not t.endswith('.')):
                    is_code[i] = True

    # Group into runs
    runs, cur, cur_flag = [], [], None
    for i in range(n):
        if cur and is_code[i] != cur_flag:
            runs.append((cur_flag, cur))
            cur = []
        cur_flag = is_code[i]
        cur.append(i)
    runs.append((cur_flag, cur))

    blocks = []
    for flag, idxs in runs:
        if flag:
            real = [i for i in idxs if kinds[i] != 'blank']
            valid = any(kinds[i] == 'strong' for i in real) and len(real) >= 1
            valid = valid or len(real) >= 2
            if valid:
                code = render_code([lines[i] for i in idxs], indent_unit)
                blocks.append(f"```{guess_lang(code)}\n{code}\n```")
                continue
        text = '\n'.join(lines[i]['text'].strip() for i in idxs)
        text = re.sub(r'\n{3,}', '\n\n', text).strip()
        if text:
            blocks.append(text)
    return '\n\n'.join(blocks).strip() + '\n'

# ======================================================================
# Getting lines out of a page
# ======================================================================
BLANK = {'x0': 0, 'x1': 0, 'y0': 0, 'y1': 0, 'text': ''}
_ENGINE = None


def get_engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = RapidOCR()
    return _ENGINE


def add_paragraph_gaps(lines):
    out, prev = [], None
    for l in lines:
        if prev is not None:
            h = max(prev['y1'] - prev['y0'], 1)
            if l['y0'] - prev['y1'] > 0.8 * h:
                out.append(dict(BLANK))
        out.append(l)
        prev = l
    return out


def digital_lines(page):
    lines = []
    for b in page.get_text("dict")["blocks"]:
        if b.get("type") != 0:
            continue
        for ln in b["lines"]:
            text = ''.join(s["text"] for s in ln["spans"]).rstrip()
            if text.strip():
                x0, y0, x1, y1 = ln["bbox"]
                lines.append({'x0': x0, 'x1': x1, 'y0': y0, 'y1': y1, 'text': text})
    return add_paragraph_gaps(lines)


def ocr_items(engine, img):
    out = engine(img)
    if NEW_API:
        if out is None or out.boxes is None or out.txts is None:
            return []
        return list(zip(out.boxes, out.txts))
    result = out[0] if out else None
    return [(r[0], r[1]) for r in (result or [])]


def ocr_lines(engine, page, zoom):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    img = np.ascontiguousarray(img[:, :, ::-1])  # RGB -> BGR

    boxes = []
    for box, txt in ocr_items(engine, img):
        txt = str(txt).strip()
        if not txt:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        boxes.append({'x0': min(xs), 'x1': max(xs), 'y0': min(ys), 'y1': max(ys), 'text': txt})
    if not boxes:
        return []

    char_w = statistics.median((b['x1'] - b['x0']) / len(b['text']) for b in boxes) or 1

    boxes.sort(key=lambda b: (b['y0'] + b['y1']) / 2)
    rows = []
    for b in boxes:
        cy = (b['y0'] + b['y1']) / 2
        if rows and abs(cy - rows[-1]['cy']) < 0.5 * rows[-1]['h']:
            r = rows[-1]
            r['boxes'].append(b)
            r['cy'] = sum((x['y0'] + x['y1']) / 2 for x in r['boxes']) / len(r['boxes'])
            r['h'] = max(r['h'], b['y1'] - b['y0'])
        else:
            rows.append({'boxes': [b], 'cy': cy, 'h': b['y1'] - b['y0']})

    lines = []
    for r in rows:
        bs = sorted(r['boxes'], key=lambda b: b['x0'])
        text = bs[0]['text']
        for prev, b in zip(bs, bs[1:]):
            gap = b['x0'] - prev['x1']
            text += ' ' * max(1, min(round(gap / char_w), 8)) + b['text']
        lines.append({'x0': bs[0]['x0'], 'x1': bs[-1]['x1'],
                      'y0': min(b['y0'] for b in bs), 'y1': max(b['y1'] for b in bs),
                      'text': text})
    return add_paragraph_gaps(lines)

# ======================================================================
# Processing pipeline (generator so the UI can show live progress)
# ======================================================================
def process_pdf(pdf_path, out_file, force_ocr, zoom, indent_unit):
    """Yields (event, page_no, total, mode, chunk).
    event is 'working' (before a page) or 'done' (after it)."""
    doc = pymupdf.open(str(pdf_path))
    try:
        if doc.needs_pass:
            raise ValueError("This PDF is password protected. Remove the password and try again.")
        total = len(doc)
        if total == 0:
            raise ValueError("This PDF does not contain any pages.")
        with open(out_file, 'w', encoding='utf-8') as f:
            for i in range(total):
                page = doc.load_page(i)
                embedded = page.get_text().strip()
                use_text_layer = (not force_ocr) and len(embedded) >= MIN_TEXT_CHARS
                mode = "text layer" if use_text_layer else "OCR"
                yield "working", i + 1, total, mode, None

                if use_text_layer:
                    lines = digital_lines(page)
                else:
                    lines = ocr_lines(get_engine(), page, zoom)

                chunk = f"----- PAGE {i + 1} -----\n{format_lines(lines, indent_unit)}\n\n"
                f.write(chunk)
                f.flush()
                yield "done", i + 1, total, mode, chunk
    finally:
        doc.close()

# ======================================================================
# HTML fragments (GOV.UK components)
# ======================================================================
HEADER_HTML = f"""
<header class="gv-header" role="banner">
  <div class="gv-wrap"><span class="gv-header__name">{APP_TITLE}</span></div>
</header>
<div class="gv-wrap">
  <div class="gv-phase">
    <strong class="gv-tag">Beta</strong>
    <span>Your file is processed on this computer and is not sent to any external service.</span>
  </div>
</div>
"""

INTRO_HTML = """
<h1 class="gv-h1">Extract text from a PDF</h1>
<p class="gv-lead">Convert a PDF into a clean text file. Scanned pages are read using OCR, and
programming code is detected and separated from the surrounding text.</p>
<h2 class="gv-h2">Upload your file</h2>
"""

OPTIONS_HTML = '<h2 class="gv-h2">Options</h2>'
RESULTS_HTML = '<h2 class="gv-h2">Results</h2>'

FOOTER_HTML = """
<footer class="gv-footer" role="contentinfo">
  <div class="gv-wrap">
    <p class="gv-footer__text">{title}. Built with PyMuPDF, RapidOCR and Gradio.</p>
  </div>
</footer>
""".format(title=APP_TITLE)


def progress_html(done, total, message):
    pct = int(100 * done / total) if total else 0
    return f"""
<div class="gv-status" role="status" aria-live="polite">
  <h3 class="gv-h3">Extracting text</h3>
  <p class="gv-body">{html.escape(message)}</p>
  <div class="gv-bar" aria-hidden="true"><div class="gv-bar__fill" style="width:{pct}%"></div></div>
  <p class="gv-hint">{done} of {total} pages complete</p>
</div>"""


def success_html(src_name, total, counts, out_file):
    rows = [
        ("File", src_name),
        ("Pages processed", total),
        ("Read from text layer", counts["text layer"]),
        ("Read using OCR", counts["OCR"]),
        ("Saved to", out_file),
    ]
    dl = "".join(
        f'<div class="gv-summary__row"><dt>{html.escape(str(k))}</dt><dd>{html.escape(str(v))}</dd></div>'
        for k, v in rows
    )
    return f"""
<div role="status" aria-live="polite">
  <div class="gv-panel">
    <h3 class="gv-panel__title">Extraction complete</h3>
    <div class="gv-panel__body">Your text file is ready to download</div>
  </div>
  <dl class="gv-summary">{dl}</dl>
</div>"""


def error_html(message):
    return f"""
<div class="gv-error" role="alert" tabindex="-1">
  <h3 class="gv-error__title">There is a problem</h3>
  <p class="gv-body gv-error__msg">{html.escape(message)}</p>
</div>"""

# ======================================================================
# Gradio handler
# ======================================================================
def run(file, force_ocr, zoom, indent_unit):
    if not file:
        yield error_html("Select a PDF file to upload."), "", None
        return

    src = Path(getattr(file, "name", file))
    if src.suffix.lower() != ".pdf":
        yield error_html("The selected file must be a PDF."), "", None
        return

    out_dir = Path.cwd() / src.stem
    out_dir.mkdir(exist_ok=True)
    out_file = out_dir / f"{src.stem}.txt"

    counts = {"text layer": 0, "OCR": 0}
    preview = ""
    total_pages = 0

    yield progress_html(0, 0, "Opening file"), "", None
    try:
        for event, n, total, mode, chunk in process_pdf(
                src, out_file, bool(force_ocr), float(zoom), int(indent_unit)):
            total_pages = total
            if event == "working":
                action = "Reading embedded text" if mode == "text layer" else "Running OCR"
                if mode == "OCR" and _ENGINE is None:
                    action = "Loading OCR engine and running OCR"
                yield progress_html(n - 1, total, f"Page {n} of {total}: {action}"), preview, None
            else:
                counts[mode] += 1
                preview += chunk
                yield progress_html(n, total, f"Page {n} of {total}: complete"), preview, None
    except Exception as exc:  # shown to the user in an error summary
        yield error_html(f"The file could not be processed. {exc}"), preview, None
        return

    yield success_html(src.name, total_pages, counts, str(out_file)), preview, str(out_file)

# ======================================================================
# GOV.UK styling (Design System colours, spacing and typography).
# The GDS Transport font and Crown logo are restricted to GOV.UK services,
# so Arial (the official fallback) is used and no logo is shown.
# ======================================================================
CSS = """
:root {
  --gv-text: #0b0c0c;
  --gv-secondary: #505a5f;
  --gv-blue: #1d70b8;
  --gv-blue-dark: #003078;
  --gv-green: #00703c;
  --gv-green-dark: #005a30;
  --gv-green-shadow: #002d18;
  --gv-red: #d4351c;
  --gv-yellow: #ffdd00;
  --gv-border: #b1b4b6;
  --gv-grey: #f3f2f1;
}

/* ---- Flatten Gradio defaults to the GOV.UK look ---- */
.gradio-container {
  max-width: none !important;
  padding: 0 !important;
  font-family: Arial, Helvetica, sans-serif !important;
  font-size: 19px;
  color: var(--gv-text);
  background: #ffffff !important;
  color-scheme: light;

  --body-background-fill: #ffffff;
  --background-fill-primary: #ffffff;
  --background-fill-secondary: #ffffff;
  --body-text-color: #0b0c0c;
  --body-text-color-subdued: #505a5f;
  --block-background-fill: #ffffff;
  --block-border-width: 0px;
  --block-border-color: transparent;
  --block-shadow: none;
  --block-radius: 0px;
  --block-padding: 0px;
  --block-label-background-fill: transparent;
  --block-label-border-width: 0px;
  --block-label-text-color: #0b0c0c;
  --block-label-text-size: 19px;
  --block-label-text-weight: 700;
  --block-info-text-color: #505a5f;
  --block-info-text-size: 17px;
  --border-color-primary: #0b0c0c;
  --input-background-fill: #ffffff;
  --input-border-color: #0b0c0c;
  --input-border-width: 2px;
  --input-radius: 0px;
  --input-shadow: none;
  --input-shadow-focus: none;
  --radius-sm: 0px; --radius-md: 0px; --radius-lg: 0px; --radius-xl: 0px;
  --checkbox-border-width: 2px;
  --checkbox-border-color: #0b0c0c;
  --checkbox-border-color-hover: #0b0c0c;
  --checkbox-border-color-focus: #ffdd00;
  --checkbox-border-color-selected: #0b0c0c;
  --checkbox-background-color: #ffffff;
  --checkbox-background-color-hover: #ffffff;
  --checkbox-background-color-selected: #0b0c0c;
  --checkbox-label-background-fill: #ffffff;
  --checkbox-label-background-fill-hover: #f3f2f1;
  --checkbox-label-background-fill-selected: #ffffff;
  --checkbox-label-border-color: #b1b4b6;
  --checkbox-label-border-color-hover: #0b0c0c;
  --checkbox-label-border-color-selected: #0b0c0c;
  --checkbox-label-border-width: 1px;
  --checkbox-label-text-color: #0b0c0c;
  --checkbox-label-text-color-selected: #0b0c0c;
  --checkbox-label-text-size: 19px;
  --checkbox-label-shadow: none;
  --checkbox-label-shadow-hover: none;
  --checkbox-label-shadow-selected: none;
}
.gradio-container .main,
.gradio-container .wrap,
.gradio-container .contain { padding: 0 !important; max-width: none !important; }
.gradio-container footer { display: none !important; }
.gradio-container .gv-bare {
  padding: 0 !important; border: none !important; background: transparent !important;
  box-shadow: none !important; min-height: 0 !important; overflow: visible !important;
}
.gradio-container a { color: var(--gv-blue); }
.gradio-container a:hover { color: var(--gv-blue-dark); }

/* ---- Layout ---- */
.gv-wrap { max-width: 960px; margin: 0 auto; padding: 0 15px; box-sizing: border-box; }
#gv-main {
  max-width: 960px; margin: 0 auto !important; padding: 0 15px 40px !important;
  box-sizing: border-box; gap: 20px !important; width: 100%;
}

/* ---- Header ---- */
.gv-header { background: var(--gv-text); border-bottom: 10px solid var(--gv-blue); padding: 14px 0 10px; }
.gv-header__name { color: #ffffff; font-size: 28px; font-weight: 700; line-height: 1.1; }

/* ---- Phase banner ---- */
.gv-phase {
  display: flex; gap: 12px; align-items: baseline;
  padding: 10px 0; border-bottom: 1px solid var(--gv-border);
  font-size: 16px; color: var(--gv-text); margin-bottom: 30px;
}
.gv-tag {
  display: inline-block; padding: 3px 8px 2px; background: var(--gv-blue); color: #ffffff;
  font-size: 16px; font-weight: 700; letter-spacing: 1px; text-transform: uppercase; line-height: 1.2;
}

/* ---- Typography ---- */
.gradio-container .gv-h1 { font-size: 36px; line-height: 1.1; font-weight: 700; margin: 0 0 20px; color: var(--gv-text); }
.gradio-container .gv-h2 { font-size: 27px; line-height: 1.15; font-weight: 700; margin: 20px 0 5px; color: var(--gv-text); }
.gradio-container .gv-h3 { font-size: 24px; line-height: 1.15; font-weight: 700; margin: 0 0 15px; color: var(--gv-text); }
.gradio-container .gv-lead { font-size: 24px; line-height: 1.25; margin: 0 0 20px; color: var(--gv-text); }
.gradio-container .gv-body { font-size: 19px; line-height: 1.32; margin: 0 0 15px; color: var(--gv-text); }
.gradio-container .gv-hint { font-size: 19px; line-height: 1.32; margin: 10px 0 0; color: var(--gv-secondary); }

/* ---- Form controls ---- */
.gradio-container input:focus-visible,
.gradio-container textarea:focus,
.gradio-container textarea:focus-visible,
.gradio-container select:focus-visible,
.gradio-container [role="button"]:focus-visible,
.gradio-container label:focus-within {
  outline: 3px solid var(--gv-yellow) !important;
  outline-offset: 0 !important;
  box-shadow: inset 0 0 0 2px var(--gv-text) !important;
}
#gv-file { border: 2px solid var(--gv-text) !important; background: #ffffff !important; }
#gv-preview textarea {
  font-family: Consolas, "Courier New", monospace !important;
  font-size: 16px !important; line-height: 1.4 !important;
  border: 2px solid var(--gv-text) !important; border-radius: 0 !important;
  background: #ffffff !important; color: var(--gv-text) !important;
}

/* ---- Button (GOV.UK green start button) ---- */
#extract-btn {
  align-self: flex-start; flex: none !important; width: auto !important; min-width: 0 !important;
  background: var(--gv-green) !important; color: #ffffff !important;
  border: 2px solid transparent !important; border-radius: 0 !important;
  box-shadow: 0 2px 0 var(--gv-green-shadow) !important;
  font-family: Arial, Helvetica, sans-serif !important;
  font-size: 19px !important; font-weight: 700 !important; line-height: 1 !important;
  padding: 12px 24px 11px !important; cursor: pointer;
}
#extract-btn:hover { background: var(--gv-green-dark) !important; }
#extract-btn:focus:not(:active) {
  background: var(--gv-yellow) !important; color: var(--gv-text) !important;
  outline: 3px solid transparent !important;
  box-shadow: 0 2px 0 var(--gv-text) !important;
}
#extract-btn:active { transform: translateY(2px); box-shadow: none !important; }

/* ---- Status: progress ---- */
.gv-status { border-left: 10px solid var(--gv-blue); padding: 15px 20px; background: #ffffff; }
.gv-bar { height: 24px; background: var(--gv-grey); border: 1px solid var(--gv-border); }
.gv-bar__fill { height: 100%; background: var(--gv-blue); transition: width 0.2s ease; }

/* ---- Status: confirmation panel ---- */
.gv-panel { background: var(--gv-green); color: #ffffff; text-align: center; padding: 30px 15px; margin-bottom: 30px; box-sizing: border-box; }
.gradio-container .gv-panel__title { color: #ffffff; font-size: 48px; line-height: 1.1; font-weight: 700; margin: 0 0 15px; }
.gv-panel__body { font-size: 36px; line-height: 1.1; }

/* ---- Status: summary list ---- */
.gv-summary { display: table; width: 100%; margin: 0 0 30px; table-layout: fixed; }
.gv-summary__row { display: table-row; }
.gv-summary dt, .gv-summary dd {
  display: table-cell; padding: 10px 20px 10px 0; margin: 0;
  border-bottom: 1px solid var(--gv-border); vertical-align: top;
  font-size: 19px; line-height: 1.32; color: var(--gv-text); word-break: break-word;
}
.gv-summary dt { width: 30%; font-weight: 700; }

/* ---- Status: error summary ---- */
.gv-error { border: 5px solid var(--gv-red); padding: 20px; }
.gradio-container .gv-error__title { font-size: 24px; font-weight: 700; margin: 0 0 15px; color: var(--gv-text); }
.gradio-container .gv-error__msg { color: var(--gv-red); font-weight: 700; margin: 0; }

/* ---- Footer ---- */
.gv-footer { background: var(--gv-grey); border-top: 1px solid var(--gv-border); padding: 25px 0 15px; margin-top: 40px; }
.gradio-container .gv-footer__text { font-size: 16px; margin: 0; color: var(--gv-text); }

@media (max-width: 640px) {
  .gradio-container .gv-h1 { font-size: 32px; }
  .gv-panel__body { font-size: 24px; }
  .gradio-container .gv-panel__title { font-size: 32px; }
  .gv-summary, .gv-summary__row, .gv-summary dt, .gv-summary dd { display: block; width: 100%; }
}
"""

FORCE_LIGHT_JS = """() => {
  const fix = () => document.body.classList.remove('dark');
  fix();
  new MutationObserver(fix).observe(document.body, {attributes: true, attributeFilter: ['class']});
}"""

THEME = gr.themes.Base(
    font=["Arial", "Helvetica", "sans-serif"],
    font_mono=["Consolas", "Courier New", "monospace"],
    radius_size=gr.themes.sizes.radius_none,
)

# Gradio 6 moved css/theme/js from Blocks() to launch(); support both.
_extras = {"css": CSS, "theme": THEME, "js": FORCE_LIGHT_JS}
if all(k in inspect.signature(gr.Blocks.launch).parameters for k in _extras):
    blocks_kwargs, launch_kwargs = {}, dict(_extras)
else:
    blocks_kwargs, launch_kwargs = dict(_extras), {}

# ======================================================================
# UI
# ======================================================================
with gr.Blocks(title=APP_TITLE, **blocks_kwargs) as demo:
    gr.HTML(HEADER_HTML, elem_classes="gv-bare")

    with gr.Column(elem_id="gv-main"):
        gr.HTML(INTRO_HTML, elem_classes="gv-bare")
        file_in = gr.File(
            label="Upload a PDF file",
            file_types=[".pdf"],
            type="filepath",
            elem_id="gv-file",
        )

        gr.HTML(OPTIONS_HTML, elem_classes="gv-bare")
        force_ocr = gr.Checkbox(
            label="Use OCR on every page",
            value=False,
            info="Select this if code or text appears as images inside pages that also contain normal text.",
        )
        zoom = gr.Radio(
            label="OCR quality",
            choices=[("Standard (faster)", 2.0), ("High (slower, more accurate)", 3.0)],
            value=2.0,
            info="Only applies to pages that are read using OCR.",
        )
        indent = gr.Radio(
            label="Code indentation",
            choices=[("2 spaces", 2), ("4 spaces", 4)],
            value=4,
            info="Indentation in detected code is rounded to a multiple of this.",
        )
        run_btn = gr.Button("Extract text", variant="primary", elem_id="extract-btn")

        gr.HTML(RESULTS_HTML, elem_classes="gv-bare")
        status = gr.HTML("", elem_classes="gv-bare")
        preview = gr.Textbox(
            label="Extracted text",
            lines=22,
            max_lines=22,
            interactive=False,
            elem_id="gv-preview",
        )
        download = gr.File(label="Download text file", interactive=False)

    gr.HTML(FOOTER_HTML, elem_classes="gv-bare")

    run_btn.click(
        run,
        inputs=[file_in, force_ocr, zoom, indent],
        outputs=[status, preview, download],
        show_progress="hidden",
    )

if __name__ == "__main__":
    demo.launch(server_name="127.0.0.1", inbrowser=True, **launch_kwargs)