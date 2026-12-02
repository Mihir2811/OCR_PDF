#!/usr/bin/env python3
"""
PDF -> clean TXT (OCR when needed, code blocks fenced)
Windows 11 friendly, CPU only, pure pip:
    pip install pymupdf rapidocr onnxruntime
"""
import re
import statistics
import sys
from pathlib import Path

try:
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    import numpy as np
except ImportError:
    print("Missing libraries. Please run:\n    pip install pymupdf rapidocr onnxruntime")
    sys.exit(1)

try:
    from rapidocr import RapidOCR
    NEW_API = True
except ImportError:
    try:
        from rapidocr_onnxruntime import RapidOCR
        NEW_API = False
    except ImportError:
        print("Missing libraries. Please run:\n    pip install pymupdf rapidocr onnxruntime")
        sys.exit(1)

# ----------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------
FORCE_OCR = False     # True = ignore embedded text and OCR every page
ZOOM = 2.0            # render scale for OCR (2 = 144 dpi, good speed/accuracy)
INDENT_UNIT = 4       # code indentation snapped to multiples of this (use 2 if needed)
MIN_TEXT_CHARS = 30   # page with fewer embedded chars gets OCR'd

# ----------------------------------------------------------------------
# Code detection
# ----------------------------------------------------------------------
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


def render_code(block):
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
        cols = INDENT_UNIT * round(cols / INDENT_UNIT)
        out.append(' ' * max(cols, 0) + t)
    return '\n'.join(out).rstrip()


def format_lines(lines) -> str:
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
            if p is not None and nx is not None and is_code[p] and (kinds[nx] in ('strong', 'weak')):
                t = lines[i]['text'].strip()
                if kinds[i] == 'blank' or (len(t) < 70 and not t.endswith('.')):
                    is_code[i] = True

    # Group into runs
    runs, cur, cur_flag = [], [], None
    for i, l in enumerate(lines):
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
                code = render_code([lines[i] for i in idxs])
                blocks.append(f"```{guess_lang(code)}\n{code}\n```")
                continue
        text = '\n'.join(lines[i]['text'].strip() for i in idxs)
        text = re.sub(r'\n{3,}', '\n\n', text).strip()
        if text:
            blocks.append(text)
    return '\n\n'.join(blocks).strip() + '\n'

# ----------------------------------------------------------------------
# Getting lines out of a page
# ----------------------------------------------------------------------
BLANK = {'x0': 0, 'x1': 0, 'y0': 0, 'y1': 0, 'text': ''}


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
    items = []
    if NEW_API:
        if out is None or out.boxes is None or out.txts is None:
            return items
        items = list(zip(out.boxes, out.txts))
    else:
        result = out[0] if out else None
        items = [(r[0], r[1]) for r in (result or [])]
    return items


def ocr_lines(engine, page):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), alpha=False)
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

    # Cluster boxes into rows by vertical centre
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

# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------
def main():
    print("=" * 60)
    print("  PDF -> Clean TXT  (RapidOCR, CPU only)")
    print("=" * 60)
    raw = input("\nEnter full path to the PDF file: ").strip().strip('"').strip("'")
    if not raw:
        print("No path given. Exiting.")
        return
    pdf_path = Path(raw).expanduser().resolve()
    if not pdf_path.exists():
        print(f"File not found: {pdf_path}")
        return
    if pdf_path.suffix.lower() != '.pdf':
        print("The file must be a .pdf")
        return

    out_dir = Path.cwd() / pdf_path.stem
    out_dir.mkdir(exist_ok=True)
    txt_file = out_dir / f"{pdf_path.stem}.txt"
    print(f"\nOutput folder : {out_dir}")
    print(f"Output file   : {txt_file}\n")

    engine = None  # created lazily, only if a page needs OCR
    doc = pymupdf.open(str(pdf_path))
    total = len(doc)

    with open(txt_file, 'w', encoding='utf-8') as f:
        for i in range(total):
            page = doc.load_page(i)
            embedded = page.get_text().strip()
            if not FORCE_OCR and len(embedded) >= MIN_TEXT_CHARS:
                mode, lines = "text layer", digital_lines(page)
            else:
                if engine is None:
                    print("Loading OCR engine...")
                    engine = RapidOCR()
                mode, lines = "OCR", ocr_lines(engine, page)

            print(f"  Page {i + 1}/{total} [{mode}]        ", end='\r')
            f.write(f"----- PAGE {i + 1} -----\n")
            f.write(format_lines(lines))
            f.write("\n\n")
            f.flush()
    doc.close()

    print("\n\nDone!")
    print(f"-> Text file: {txt_file}")


if __name__ == "__main__":
    main()