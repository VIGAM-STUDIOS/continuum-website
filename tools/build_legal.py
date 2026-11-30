"""Build legal PDFs (and optionally legal.html) from the Markdown sources.

Usage:
    python tools/build_legal.py                      # Continuum: PDFs + legal.html
    python tools/build_legal.py <legal_dir> --brand KLANG --pdf-only

Requires PyMuPDF (`pip install pymupdf`). The Markdown subset handled here is
exactly what the legal docs use: headings, paragraphs, bold/italic/code,
links, bullet and numbered lists, tables, and horizontal rules.
"""

from __future__ import annotations

import argparse
import html
import io
import re
from pathlib import Path

DOCS = [
    ("terms", "Terms-of-Service", "Terms of Service"),
    ("privacy", "Privacy-Policy", "Privacy Policy"),
    ("refunds", "Refund-and-Cancellation-Policy", "Refund Policy"),
    ("merchant", "Merchant-and-Support-Information", "Merchant Info"),
]

# Readable titles for the web page and PDF running header.
TITLES = {
    "Terms-of-Service": "Terms of Service & End User License Agreement",
    "Privacy-Policy": "Privacy Policy",
    "Refund-and-Cancellation-Policy": "Refund & Cancellation Policy",
    "Merchant-and-Support-Information": "Merchant & Support Information",
}


# --------------------------------------------------------------------------
# Markdown -> HTML (small, purpose-built)
# --------------------------------------------------------------------------
def inline(text: str) -> str:
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", out)
    return out


def md_to_html(md: str) -> tuple[str, str]:
    """Return (title, body_html) — the H1 is returned separately."""
    lines = md.splitlines()
    out: list[str] = []
    title = ""
    i = 0
    para: list[str] = []

    def flush_para():
        if para:
            parts = []
            for ln in para:
                hard = ln.endswith("  ")
                parts.append(inline(ln.strip()) + ("<br>" if hard else " "))
            text = "".join(parts).strip()
            text = re.sub(r"<br>$", "", text)
            out.append(f"<p>{text}</p>")
            para.clear()

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if not s:
            flush_para()
            i += 1
            continue
        if s.startswith("# "):
            flush_para()
            title = s[2:].strip()
        elif s.startswith("### "):
            flush_para()
            out.append(f"<h3>{inline(s[4:])}</h3>")
        elif s.startswith("## "):
            flush_para()
            out.append(f"<h2>{inline(s[3:])}</h2>")
        elif s == "---":
            flush_para()
            out.append("<hr>")
        elif s.startswith("|"):
            flush_para()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
            head, body = cells[0], [r for r in cells[2:]]
            t = ["<table><thead><tr>"]
            t += [f"<th>{inline(c)}</th>" for c in head]
            t.append("</tr></thead><tbody>")
            for r in body:
                t.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table>")
            out.append("".join(t))
            continue
        elif re.match(r"^(\* |\d+\. )", s):
            flush_para()
            ordered = bool(re.match(r"^\d+\. ", s))
            tag = "ol" if ordered else "ul"
            items: list[str] = []
            while i < len(lines):
                cur = lines[i]
                cs = cur.strip()
                if re.match(r"^(\* |\d+\. )", cs) and not cur.startswith("  "):
                    items.append(re.sub(r"^(\* |\d+\. )", "", cs))
                elif cur.startswith("  ") and re.match(r"^(\* |\d+\. )", cs) and items:
                    # nested list item: collect into a sub-list
                    sub_ordered = bool(re.match(r"^\d+\. ", cs))
                    sub = []
                    while i < len(lines) and lines[i].startswith("  ") and lines[i].strip():
                        sub.append(re.sub(r"^(\* |\d+\. )", "", lines[i].strip()))
                        i += 1
                    st = "ol" if sub_ordered else "ul"
                    items[-1] = (items[-1], st, sub)  # type: ignore[assignment]
                    continue
                else:
                    break
                i += 1
            parts = [f"<{tag}>"]
            for it in items:
                if isinstance(it, tuple):
                    text, st, sub = it
                    subhtml = f"<{st}>" + "".join(f"<li>{inline(x)}</li>" for x in sub) + f"</{st}>"
                    parts.append(f"<li>{inline(text)}{subhtml}</li>")
                else:
                    parts.append(f"<li>{inline(it)}</li>")
            parts.append(f"</{tag}>")
            out.append("".join(parts))
            continue
        else:
            para.append(ln)
        i += 1
    flush_para()
    return title, "\n".join(out)


# --------------------------------------------------------------------------
# PDF (PyMuPDF Story) — matches the existing KLANG legal PDF look
# --------------------------------------------------------------------------
PDF_CSS = """
* { font-family: serif; }
body { font-size: 9.5pt; line-height: 1.45; color: #1a1a1a; }
h1 { font-size: 15pt; text-align: center; font-weight: bold; margin: 4pt 0 12pt 0; }
h2 { font-size: 11pt; font-weight: bold; margin: 10pt 0 5pt 0; border-bottom: 0.6pt solid #222; padding-bottom: 2pt; }
h3 { font-size: 10pt; font-weight: bold; margin: 8pt 0 3pt 0; }
p { margin: 0 0 6pt 0; text-align: justify; }
ul, ol { margin: 0 0 6pt 0; }
li { margin: 0 0 2pt 0; }
code { font-family: monospace; font-size: 8.5pt; color: #444; }
a { color: #1a1a1a; text-decoration: none; }
hr { color: #cccccc; margin: 6pt 0; }
table { border-collapse: collapse; width: 100%; margin: 4pt 0 8pt 0; }
th { background-color: #f2f2f2; font-weight: bold; font-size: 8pt; text-align: left; padding: 4pt; border: 0.5pt solid #bbbbbb; }
td { font-size: 8pt; padding: 4pt; border: 0.5pt solid #bbbbbb; vertical-align: top; }
"""


def build_pdf(md_path: Path, pdf_path: Path, brand: str) -> None:
    import pymupdf

    title, body = md_to_html(md_path.read_text(encoding="utf-8"))
    doc_html = f"<h1>{html.escape(title)}</h1>\n{body}"
    story = pymupdf.Story(html=doc_html, user_css=PDF_CSS)
    page_rect = pymupdf.paper_rect("a4")
    where = page_rect + (50, 50, -50, -50)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    more = 1
    while more:
        dev = writer.begin_page(page_rect)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()

    # Running header/footer + page numbers.
    doc = pymupdf.open("pdf", buf.getvalue())
    n = doc.page_count
    short = TITLES.get(md_path.stem, title)
    for pno, page in enumerate(doc):
        w, h = page.rect.width, page.rect.height
        page.insert_text((50, 30), "VIGAM LABS | LEGAL COMPLIANCE", fontname="tibo", fontsize=7)
        right = f"{brand} · {short}".upper()
        tw = pymupdf.get_text_length(right, fontname="tiit", fontsize=7)
        page.insert_text((w - 50 - tw, 30), right, fontname="tiit", fontsize=7, color=(0.35, 0.35, 0.35))
        page.draw_line((50, 36), (w - 50, 36), color=(0.75, 0.75, 0.75), width=0.5)
        page.draw_line((50, h - 36), (w - 50, h - 36), color=(0.75, 0.75, 0.75), width=0.5)
        page.insert_text((50, h - 24), "OFFICIAL LEGAL INSTRUMENT · ALL RIGHTS RESERVED", fontname="tiro", fontsize=6.5, color=(0.45, 0.45, 0.45))
        pg = f"Page {pno + 1} of {n}"
        pw = pymupdf.get_text_length(pg, fontname="tibo", fontsize=7)
        page.insert_text((w - 50 - pw, h - 24), pg, fontname="tibo", fontsize=7)
    pdf_path.write_bytes(doc.tobytes(garbage=3, deflate=True))
    doc.close()


# --------------------------------------------------------------------------
# legal.html for the Continuum site
# --------------------------------------------------------------------------
def build_html(legal_dir: Path, template: Path, out: Path) -> None:
    tabs, panels = [], []
    for idx, (slug, stem, label) in enumerate(DOCS):
        title, body = md_to_html((legal_dir / f"{stem}.md").read_text(encoding="utf-8"))
        active = " active" if idx == 0 else ""
        sel = "true" if idx == 0 else "false"
        tabs.append(
            f'<button class="legal-tab{active}" role="tab" id="tab-{slug}" '
            f'aria-selected="{sel}" aria-controls="panel-{slug}" data-target="{slug}">{label}</button>'
        )
        panels.append(
            f'<section class="legal-panel{active}" id="panel-{slug}" role="tabpanel" aria-labelledby="tab-{slug}">\n'
            f'<div class="legal-doc-head"><h2 class="legal-doc-title">{html.escape(TITLES.get(stem, title))}</h2>'
            f'<a class="legal-pdf" href="./legal/{stem}.pdf" download>Download PDF</a></div>\n'
            f'<article class="legal-body">\n{body}\n</article>\n</section>'
        )
    page = template.read_text(encoding="utf-8")
    page = page.replace("<!--LEGAL_TABS-->", "\n".join(tabs))
    page = page.replace("<!--LEGAL_PANELS-->", "\n".join(panels))
    out.write_text(page, encoding="utf-8", newline="\n")


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser()
    ap.add_argument("legal_dir", nargs="?", default=str(root / "legal"))
    ap.add_argument("--brand", default="CONTINUUM")
    ap.add_argument("--pdf-only", action="store_true")
    a = ap.parse_args()
    legal_dir = Path(a.legal_dir)
    for _, stem, _ in DOCS:
        build_pdf(legal_dir / f"{stem}.md", legal_dir / f"{stem}.pdf", a.brand)
        print("wrote", legal_dir / f"{stem}.pdf")
    if not a.pdf_only:
        build_html(legal_dir, root / "tools" / "legal.template.html", root / "legal.html")
        print("wrote", root / "legal.html")


if __name__ == "__main__":
    main()
