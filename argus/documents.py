"""Documents agents can hand you: PDF reports written from markdown, without running any code.

Uses the open-source fpdf2 (PDF) and Python-Markdown libraries. Files go to your output folder
(`output_dir`, default ~/Documents/Argus), get a fresh name every time (nothing is ever overwritten), and can be
downloaded from the web app at /api/files/<name>.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from .skills import _cfg, skill

FONT_SETS = [  # (regular, bold, italic, bold-italic, unicode fallback)
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
     "/System/Library/Fonts/Supplemental/Arial Italic.ttf", "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf",
     "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
     None),
]
MAX_CHARS = 400_000


def output_dir() -> Path:
    d = Path(_cfg().get("output_dir") or "~/Documents/Argus").expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_name(name: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9 _.-]+", "", Path(name or "document").stem).strip(" .-_")[:80] or "document"
    return stem.replace(" ", "_") + ext


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for i in range(1, 1000):
        p = path.with_name(f"{path.stem}-{stamp}{f'-{i}' if i > 1 else ''}{path.suffix}")
        if not p.exists():
            return p
    raise RuntimeError("could not find a free file name")


def _pdf(title: str):
    from fpdf import FPDF

    class Doc(FPDF):
        def footer(self):
            self.set_y(-12)
            self.set_font(self.base_font, size=8)
            self.set_text_color(130, 130, 130)
            self.cell(0, 8, f"{title[:90]}  ·  page {self.page_no()}/{{nb}}", align="C")

    pdf = Doc(format="A4")
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.base_font = "Helvetica"
    for reg, bold, it, bi, uni in FONT_SETS:
        if Path(reg).exists():
            pdf.add_font("Body", "", reg)
            pdf.add_font("Body", "B", bold if Path(bold).exists() else reg)
            pdf.add_font("Body", "I", it if Path(it).exists() else reg)
            pdf.add_font("Body", "BI", bi if Path(bi).exists() else reg)
            if uni and Path(uni).exists():
                pdf.add_font("Uni", "", uni)
                pdf.set_fallback_fonts(["Uni"])
            pdf.base_font = "Body"
            break
    return pdf


def _latin(text: str) -> str:
    """Core PDF fonts only know Latin-1: swap typographic characters for close equivalents."""
    table = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "•": "*",
             "…": "...", "→": "->", " ": " "}
    return "".join(table.get(c, c) for c in text).encode("latin-1", "replace").decode("latin-1")


def render_pdf(title: str, content: str, path: Path) -> int:
    import markdown

    pdf = _pdf(title)
    if pdf.base_font == "Helvetica":
        title, content = _latin(title), _latin(content)
    pdf.add_page()
    m = re.match(r"\A\s*#\s+(.+?)\s*\n", content)
    if m:  # the document brings its own title: use it once, as the big heading
        title, content = m[1].strip(), content[m.end():]
    pdf.set_font(pdf.base_font, "B", 20)
    pdf.set_text_color(30, 30, 46)
    pdf.multi_cell(0, 9, title, align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(pdf.base_font, size=9)
    pdf.set_text_color(120, 120, 130)
    pdf.cell(0, 6, f"Prepared by Argus · {datetime.now():%d %B %Y}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_text_color(25, 25, 30)
    pdf.set_font(pdf.base_font, size=10.5)
    body = content
    html = markdown.markdown(body, extensions=["tables", "sane_lists", "fenced_code"])
    html = re.sub(r"<(/?)code>", r"<\1tt>", html)  # fpdf2 renders <tt> as monospace
    try:
        pdf.write_html(html, font_family=pdf.base_font, table_line_separators=True, ul_bullet_char="•" if pdf.base_font != "Helvetica" else "-")
    except Exception:  # unusual markup: fall back to clean plain text rather than failing
        pdf.set_font(pdf.base_font, size=10.5)
        plain = re.sub(r"<[^>]+>", "", html)
        pdf.multi_cell(0, 5.5, plain)
    pdf.output(str(path))
    path.with_suffix(".md").write_text(content if not m else f"# {title}\n\n{content}")  # editable source, next to the PDF
    return pdf.pages_count


@skill
def make_pdf(title: str, content: str, filename: str = "") -> str:
    """Create a nicely formatted PDF (A4) from markdown and save it for the owner. Use this for reports,
    briefs, prep notes and summaries; no code needed. Supports headings, bold/italic, lists, tables, links,
    quotes and code blocks.

    Args:
        title: document title, shown at the top
        content: the full document in markdown
        filename: optional file name, e.g. "Market_Report" (".pdf" is added)
    """
    if not content.strip():
        return "Not created: the content is empty."
    if len(content) > MAX_CHARS:
        return f"Not created: the content is too long ({len(content) // 1000}k characters; max {MAX_CHARS // 1000}k)."
    path = _unique(output_dir() / safe_name(filename or title, ".pdf"))
    try:
        pages = render_pdf(title.strip()[:200] or "Document", content, path)
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"PDF failed: {type(e).__name__}: {e}"
    shown = str(path).replace(str(Path.home()), "~", 1)
    return f"Saved the PDF ({pages} page{'s' if pages != 1 else ''}): {shown}\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


def file_path(name: str) -> Path | None:
    """The web app's download endpoint: plain names inside the output folder only."""
    if not name or name != Path(name).name or name.startswith("."):
        return None
    p = output_dir() / name
    try:
        real = p.resolve(strict=True)
    except OSError:
        return None
    return real if real.parent == output_dir().resolve() and real.is_file() else None


# --------------------------------------------------------------------------- Word, Excel and PowerPoint (open source)
# Argus' own versions of the document skills: python-docx, openpyxl and python-pptx, no code execution needed.

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")


def _runs(par, text: str) -> None:
    """Add markdown-ish inline text (bold, italic, code, links) to a python-docx paragraph."""
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = par.add_run(part[1:-1])
            r.font.name = "Courier New"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            par.add_run(part[1:-1]).italic = True
        elif part.startswith("["):
            m = re.match(r"\[([^\]]+)\]\(([^)]+)\)", part)
            par.add_run(f"{m[1]} ({m[2]})" if m else part)
        else:
            par.add_run(part)


def render_docx(title: str, content: str, path: Path) -> int:
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    m = re.match(r"\A\s*#\s+(.+?)\s*\n", content)
    if m:
        title, content = m[1].strip(), content[m.end():]
    doc.add_heading(title, level=0)
    meta = doc.add_paragraph()
    r = meta.add_run(f"Prepared by Argus · {datetime.now():%d %B %Y}")
    r.font.size, r.font.color.rgb = Pt(9), RGBColor(0x78, 0x78, 0x82)
    lines = content.splitlines()
    i, count = 0, 0
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("```"):
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            p = doc.add_paragraph()
            run = p.add_run("\n".join(block))
            run.font.name, run.font.size = "Courier New", Pt(9.5)
        elif re.match(r"^\|.*\|\s*$", line):
            rows = []
            while i < len(lines) and re.match(r"^\|.*\|\s*$", lines[i].rstrip()):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            i -= 1
            if rows:
                width = max(len(r) for r in rows)
                t = doc.add_table(rows=len(rows), cols=width)
                t.style = "Light Grid Accent 1"
                for ri, row in enumerate(rows):
                    for ci in range(width):
                        cell = t.cell(ri, ci)
                        cell.text = ""
                        _runs(cell.paragraphs[0], row[ci] if ci < len(row) else "")
                        if ri == 0:
                            for run in cell.paragraphs[0].runs:
                                run.bold = True
        elif m := re.match(r"^(#{1,4})\s+(.*)", line):
            doc.add_heading(m[2].strip(), level=min(len(m[1]), 4))
        elif m := re.match(r"^(\s*)[-*+]\s+(.*)", line):
            _runs(doc.add_paragraph(style="List Bullet" if len(m[1]) < 2 else "List Bullet 2"), m[2])
        elif m := re.match(r"^(\s*)\d+[.)]\s+(.*)", line):
            _runs(doc.add_paragraph(style="List Number"), m[2])
        elif line.startswith(">"):
            _runs(doc.add_paragraph(style="Intense Quote"), line.lstrip("> "))
        elif re.fullmatch(r"\s*(-{3,}|\*{3,})\s*", line):
            doc.add_page_break()
        elif line.strip():
            para = [line.strip()]
            while i + 1 < len(lines) and lines[i + 1].strip() and not re.match(r"^(#|\s*[-*+]\s|\s*\d+[.)]\s|>|\||```)", lines[i + 1]):
                i += 1
                para.append(lines[i].strip())
            _runs(doc.add_paragraph(), " ".join(para))
        i += 1
        count += 1
    doc.core_properties.title, doc.core_properties.author = title[:200], "Argus"
    doc.save(str(path))
    path.with_suffix(".md").write_text(f"# {title}\n\n{content}")
    return count


@skill
def make_docx(title: str, content: str, filename: str = "", open_in: str = "") -> str:
    """Create a Word document (.docx) from markdown: headings, paragraphs, bold/italic, bullet and numbered lists,
    tables, quotes, code blocks, and page breaks (a line with ---). For letters, memos, proposals, reports. open_in:
    the app to open it in, e.g. "Pages", when the user asked for it there.

    Args:
        title: document title
        content: the document in markdown
        filename: optional file name (".docx" is added)
        open_in: optional app to open it in once it's saved, e.g. "Pages" or "Microsoft Word"
    """
    if not content.strip():
        return "Not created: the content is empty."
    if len(content) > MAX_CHARS:
        return "Not created: the content is too long."
    path = _unique(output_dir() / safe_name(filename or title, ".docx"))
    try:
        render_docx(title.strip()[:200] or "Document", content, path)
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"Word document failed: {type(e).__name__}: {e}"
    opened = ("\n" + _open_in(str(open_in).strip(), path)) if str(open_in or "").strip() else ""
    return f"Saved the Word document: {str(path).replace(str(Path.home()), '~', 1)}{opened}\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


DANGEROUS_FORMULA = re.compile(r"^\s*[=+\-@].*\b(WEBSERVICE|HYPERLINK|IMPORTXML|IMPORTDATA|IMPORTHTML|IMPORTRANGE|IMAGE|FILTERXML|CALL|REGISTER|EXEC|DDE)\b|\|", re.I)


class _Text(str):
    pass


def _cell(v):
    if isinstance(v, str):
        s = v.strip()
        if s.startswith(("=", "+", "-", "@")) and DANGEROUS_FORMULA.search(s):
            return _Text(s)  # formulas that can call out to the web or run commands become plain text
        if re.fullmatch(r"-?\d+", s) and len(s) < 16 and not (len(s) > 1 and s.startswith("0")):
            return int(s)
        if re.fullmatch(r"-?\d+\.\d+", s):
            return float(s)
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v


def _workbook(data):
    """{"Sheet name": rows}, also from the other ways a model writes a workbook: only rows, or [{"name": "Costs", "rows": [...]}]."""
    def one(d) -> bool:
        return isinstance(d, dict) and isinstance(d.get("rows", d.get("data")), list) and any(
            isinstance(d.get(k), str) for k in ("name", "title", "sheet"))

    if one(data):
        data = [data]
    if not isinstance(data, list):
        return data
    if not data or not all(map(one, data)):
        return {"Sheet1": data}
    out: dict = {}
    for d in data:
        head = d.get("headers") or d.get("columns")
        name = next(d[k] for k in ("name", "title", "sheet") if isinstance(d.get(k), str))
        out[name] = [*([head] if isinstance(head, list) else []), *_table(d.get("rows", d.get("data")))]
    return out


def _table(rows: list) -> list:
    """Rows as lists: [{"Item": "Rent", "Cost": 500}, ...] gets its header row."""
    if not rows or not all(isinstance(r, dict) for r in rows):
        return rows
    head = list(dict.fromkeys(k for r in rows for k in r))
    return [head, *([r.get(k, "") for k in head] for r in rows)]


@skill
def make_xlsx(sheets: str, filename: str = "workbook", title: str = "", open_in: str = "") -> str:
    """Create an Excel workbook (.xlsx). Formatted header row, frozen panes, filters, sensible column widths,
    numbers stored as numbers, and normal formulas like =SUM(B2:B9) kept as formulas. open_in: the app to open it
    in, e.g. "Numbers", when the user asked for it there.

    Args:
        sheets: JSON: {"Sheet name": [["Header A", "Header B"], ["row 1", 12], ...], "Other": [...]}; or CSV text for one sheet
        filename: file name (".xlsx" is added)
        title: optional title, stored in the file's properties
        open_in: optional app to open it in once it's saved, e.g. "Numbers" or "Microsoft Excel"
    """
    import csv
    import io
    import json

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    try:
        data = _workbook(json.loads(sheets))
    except (json.JSONDecodeError, TypeError):
        data = {"Sheet1": list(csv.reader(io.StringIO(sheets or "")))}
    if not isinstance(data, dict) or not data or not all(isinstance(v, list) for v in data.values()):
        return "Not created: give JSON like {\"Sheet\": [[headers], [row], ...]} or CSV text."
    if sum(len(v) for v in data.values()) > 200_000:
        return "Not created: more than 200,000 rows."
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in list(data.items())[:50]:
        rows = _table(rows)
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "", str(name))[:31] or "Sheet")
        for row in rows:
            vals = [_cell(v) for v in (row if isinstance(row, list) else [row])]
            ws.append(vals)
            for c, v in zip(ws[ws.max_row], vals):
                if isinstance(v, _Text):
                    c.value, c.data_type = str(v), "s"
        if rows:
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="4F46E5")
                c.alignment = Alignment(vertical="center")
            ws.freeze_panes = "A2"
            if ws.max_row > 1:
                ws.auto_filter.ref = ws.dimensions
            for col in ws.columns:
                width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
                ws.column_dimensions[get_column_letter(col[0].column)].width = min(60, max(9, width + 2))
    wb.properties.title, wb.properties.creator = (title or filename)[:200], "Argus"
    path = _unique(output_dir() / safe_name(filename or title or "workbook", ".xlsx"))
    try:
        wb.save(str(path))
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"Excel workbook failed: {type(e).__name__}: {e}"
    opened = ("\n" + _open_in(str(open_in).strip(), path)) if str(open_in or "").strip() else ""
    return f"Saved the Excel workbook ({len(wb.sheetnames)} sheet(s)): {str(path).replace(str(Path.home()), '~', 1)}{opened}\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


# Slide designs. Colours are hex; "accents" colour the cards in turn.
SLIDE_THEMES = {
    "light": {"bg": ("FFFFFF", "F4F6FB"), "hero": ("312E81", "4F46E5"), "hero_text": "FFFFFF", "hero_sub": "E0E7FF",
              "title": "0F172A", "text": "334155", "muted": "64748B", "card": "FFFFFF", "line": "E2E8F0",
              "card_title": "0F172A", "card_text": "475569",
              "accents": ("4F46E5", "0EA5E9", "10B981", "F59E0B", "EC4899", "8B5CF6"),
              "about": "white background, deep indigo header, white cards with indigo, sky, green and amber accents"},
    "dark": {"bg": ("0B1020", "18224D"), "hero": ("0E1530", "1F2C63"), "hero_text": "FFFFFF", "hero_sub": "A5B4FC",
             "title": "FFFFFF", "text": "CBD5E1", "muted": "94A3B8", "card": "17204A", "line": "2B3A78",
             "card_title": "FFFFFF", "card_text": "CBD5E1",
             "accents": ("22D3EE", "A78BFA", "34D399", "FBBF24", "F472B6", "60A5FA"),
             "about": "deep navy background (high contrast for stages and projectors), white headings, navy cards "
                      "with cyan, violet, green and amber accents"},
    "vivid": {"bg": ("FFFFFF", "FDF4FF"), "hero": ("4338CA", "C026D3"), "hero_text": "FFFFFF", "hero_sub": "FAE8FF",
              "title": "1E1B4B", "text": "3F3F46", "muted": "71717A", "card": "", "line": "E4E4E7",
              "card_title": "FFFFFF", "card_text": "FFFFFF",
              "accents": ("4F46E5", "0891B2", "059669", "D97706", "DB2777", "7C3AED"),
              "about": "indigo-to-magenta gradient header, cards in solid indigo, teal, green, amber, pink and violet "
                       "with white text"},
}


def _slide_theme(theme: str) -> str:
    t = str(theme or "").lower()
    if t in SLIDE_THEMES:
        return t
    if re.search(r"colou?r|vivid|vibrant|bright|bold|gradient|playful|pop", t):
        return "vivid"
    if re.search(r"dark|night|navy|black|stage|conference|projector|tech", t):
        return "dark"
    return "light"


def _slide_font() -> str:
    """A clean sans-serif that's on this computer (the deck is made for whoever runs Argus here)."""
    import sys

    return "Avenir Next" if sys.platform == "darwin" else "Segoe UI" if sys.platform == "win32" else "Calibri"


def _plain(text: str) -> str:
    return re.sub(r"\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`", lambda x: x[1] or x[2] or x[3], text).strip()


def _parse_slide(part: str) -> tuple[str, list[dict], list[str], list[str]]:
    """One markdown slide -> (heading, bullet items [{text, subs}], paragraphs, speaker notes)."""
    lines = part.splitlines()
    head = re.sub(r"^#+\s*", "", lines[0]).strip() if lines and lines[0].lstrip().startswith("#") else ""
    body = lines[1:] if head else lines
    notes = [ln.split(":", 1)[1].strip() for ln in body if ln.lower().startswith("notes:")]
    items: list[dict] = []
    paras: list[str] = []
    for ln in body:
        if not ln.strip() or ln.lower().startswith("notes:"):
            continue
        m = re.match(r"^(\s*)(?:[-*+•]|\d+[.)])\s+(.*)", ln)
        if m and len(m[1]) >= 2 and items:
            items[-1]["subs"].append(m[2].strip()[:600])
        elif m:
            items.append({"text": m[2].strip()[:600], "subs": []})
        elif re.match(r"^#+\s", ln.strip()) and items:  # a sub-heading: a new item
            items.append({"text": re.sub(r"^#+\s*", "", ln.strip())[:600], "subs": []})
        else:
            paras.append(ln.strip()[:1000])
    return _plain(head)[:200], items, paras, notes


def _beyond(head: str, title: str) -> str:
    """What a single page's heading adds to the deck title: ("Argus: Your AI assistant", "Argus") -> "Your AI assistant"."""
    h, t = head.strip(), title.strip()
    if not h or h.lower() in t.lower():
        return ""
    if t and h.lower().startswith(t.lower()):
        return h[len(t):].lstrip(" :-–—|,").strip()
    return h


def _card_parts(item: dict) -> tuple[str, str]:
    """A bullet as a card: "**Name**: what it is" or "Name: what it is" -> (Name, what it is)."""
    text = item["text"]
    m = re.match(r"^\*\*(.+?)\*\*\s*[:\-–—]?\s*(.*)$", text) or re.match(r"^([^:]{2,48}):\s+(.*)$", text)
    title, desc = (_plain(m[1]), _plain(m[2])) if m else ((_plain(text), "") if len(_plain(text)) <= 48 else ("", _plain(text)))
    desc = "\n".join(x for x in [desc, *(_plain(s) for s in item["subs"])] if x)
    return title, desc


def _rgb(hex6: str):
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(hex6)


def _gradient(fill, colors: tuple[str, str], angle: float) -> None:
    fill.gradient()
    fill.gradient_angle = angle
    stops = fill.gradient_stops
    stops[0].position, stops[1].position = 0.0, 1.0
    stops[0].color.rgb, stops[1].color.rgb = _rgb(colors[0]), _rgb(colors[1])


def _box(slide, x, y, w, h, color: str, rounded: float = 0.0):
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
                                 Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded:
        shp.adjustments[0] = rounded
    shp.fill.solid()
    shp.fill.fore_color.rgb = _rgb(color)
    shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def _words(slide, x, y, w, h, paras: list[tuple[str, float, str, bool]], font: str, anchor=None, after: float = 6):
    """A text box: paras = [(text, size in pt, colour, bold)]."""
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Inches, Pt

    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(0.04)
    tf.vertical_anchor = anchor or MSO_ANCHOR.TOP
    for i, (text, size, color, bold) in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(after)
        r = p.add_run()
        r.text = text
        r.font.size, r.font.bold, r.font.name = Pt(size), bold, font
        r.font.color.rgb = _rgb(color)
    return tb


def _title(slide, x, y, w, h, text: str, size: float, color: str, font: str, bold: bool = True, idx: int = 0):
    """Fill the slide's own title (or subtitle, idx 1) placeholder: Keynote's slide list, the outline and screen
    readers read it, unlike a plain text box."""
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.util import Inches, Pt

    ph = slide.placeholders[idx]
    ph.left, ph.top, ph.width, ph.height = Inches(x), Inches(y), Inches(w), Inches(h)
    tf = ph.text_frame
    tf.text = ""
    tf.word_wrap, tf.auto_size, tf.vertical_anchor = True, MSO_AUTO_SIZE.NONE, MSO_ANCHOR.TOP
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(0.04)
    para = tf.paragraphs[0]
    para.alignment = PP_ALIGN.LEFT
    r = para.add_run()
    r.text = text
    r.font.size, r.font.bold, r.font.name = Pt(size), bold, font
    r.font.color.rgb = _rgb(color)
    tree = ph._element.getparent()  # in front of the shapes drawn after it (a header band)
    tree.remove(ph._element)
    tree.append(ph._element)
    return ph


def _lines(text: str, width: float, size: float) -> int:
    """How many lines text takes in a box `width` inches wide at `size` pt (a rough estimate: ~0.5 em a letter)."""
    per_line = max(8, int(width * 72 / (size * 0.52)))
    return sum(max(1, -(-len(ln) // per_line)) for ln in (text or "").split("\n"))


def _card_height(title: str, desc: str, width: float, size: float) -> float:
    """Inches a card needs: the accent bar, the title at size + 4 and the text at size, with padding."""
    inner = width - 0.5
    h = (_lines(title, inner, size + 4) * (size + 4) if title else 0) + (_lines(desc, inner, size) * size if desc else 0)
    return h * 1.32 / 72 + 0.75


def _cards(slide, items: list[dict], top: float, bottom: float, th: dict, font: str, lead: str = "") -> None:
    n = len(items)
    cols = {1: 1, 2: 2, 3: 3, 4: 2, 5: 3, 6: 3}[n]
    rows = -(-n // cols)
    left, width, gap = 0.75, 11.83, 0.3
    cw = (width - gap * (cols - 1)) / cols
    lead_h = 0.7 if lead else 0.0
    room = (bottom - top - lead_h - gap * (rows - 1)) / rows
    parts = [_card_parts(it) for it in items]
    size = next((z for z in (18, 17, 16, 15, 14, 13, 12) if max(_card_height(t, d, cw, z) for t, d in parts) <= room), 11)
    ch = min(room, max(max(_card_height(t, d, cw, size) for t, d in parts) + 0.3, 1.6))  # no tall, empty cards
    top += max(0.0, bottom - top - lead_h - rows * ch - gap * (rows - 1)) * 0.4  # short cards sit a bit above the middle
    if lead:
        _words(slide, left, top, width, 0.6, [(lead, 18, th["muted"], False)], font)
        top += lead_h
    for i, (title, desc) in enumerate(parts):
        r, c = divmod(i, cols)
        in_row = min(cols, n - r * cols)
        x = left + (width - (in_row * cw + gap * (in_row - 1))) / 2 + c * (cw + gap)  # a short last row is centred
        y = top + r * (ch + gap)
        accent = th["accents"][i % len(th["accents"])]
        card = _box(slide, x, y, cw, ch, th["card"] or accent, rounded=0.06)
        if th["card"]:
            card.line.color.rgb = _rgb(th["line"])
            card.line.width = 9525  # 0.75 pt
        _box(slide, x + 0.28, y + 0.26, 0.55, 0.07, accent if th["card"] else "FFFFFF")
        paras = ([(title, size + 4, th["card_title"], True)] if title else []) \
            + [(ln, size, th["card_text"], False) for ln in desc.split("\n") if ln]
        _words(slide, x + 0.24, y + 0.45, cw - 0.48, ch - 0.55, paras, font, after=5)


def _bullets(slide, items: list[dict], paras: list[str], top: float, bottom: float, th: dict, font: str) -> None:
    from pptx.util import Inches, Pt

    lines = [(p, 0) for p in paras] + [(x, lv) for it in items for x, lv in [(it["text"], 1)] + [(s, 2) for s in it["subs"]]]
    room = (bottom - top) * 72

    def height(z: float) -> float:
        return sum(_lines(_plain(t), 11.2 if lv < 2 else 10.6, z if lv < 2 else z - 3) * (z if lv < 2 else z - 3) * 1.25
                   + z * 0.45 for t, lv in lines)

    size = next((z for z in (28, 26, 24, 22, 20, 18, 16, 15, 14, 13, 12) if height(z) <= room), 11)
    tb = slide.shapes.add_textbox(Inches(0.75), Inches(top), Inches(11.83), Inches(bottom - top))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, (text, level) in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(size * 0.45)
        if level:
            mark = p.add_run()
            mark.text = ("●   " if level == 1 else "        –   ")
            mark.font.size, mark.font.name = Pt(size * (0.7 if level == 1 else 1)), font
            mark.font.color.rgb = _rgb(th["accents"][0] if level == 1 else th["muted"])
        r = p.add_run()
        r.text = _plain(text)[:1000]
        r.font.size, r.font.name = Pt(size if level < 2 else size - 3), font
        r.font.color.rgb = _rgb(th["text"] if level < 2 else th["muted"])


def _content(slide, items: list[dict], paras: list[str], top: float, bottom: float, th: dict, font: str) -> str:
    """Cards for 2-6 short points, else a bullet list. Returns what it drew."""
    lead = paras[0] if len(paras) == 1 and len(paras[0]) <= 220 and items else ""
    if 2 <= len(items) <= 6 and (lead or not paras) and all(len(it["text"]) + sum(map(len, it["subs"])) <= 260 for it in items):
        _cards(slide, items, top, bottom, th, font, lead=_plain(lead))
        return f"{len(items)} cards" + (" under a lead line" if lead else "")
    if items or paras:
        _bullets(slide, items, paras, top, bottom, th, font)
        return f"{len(items)} bullet points" + (f" and {len(paras)} line(s) of text" if paras else "")
    return "no body text"


def _open_in(app: str, path: Path) -> str:
    """Open what was just made in the app the user asked for: a sentence for the result."""
    from . import desktopctl, security

    if not desktopctl.settings()["enabled"]:
        return (f"Not opened in {app}: working in apps is off (the user can turn it on in Settings → Desktop apps, "
                "or open the file from the link).")
    why = desktopctl.blocked(app)
    if why:
        return f"Not opened in {app}: {why}."
    # the same rules as desktop_open: a team agent, a rule of yours or "ask before each step" means it doesn't open here
    decision, reason = security.decide("desktop_open", json.dumps({"app": app, "file": str(path)}), _cfg(), False)
    if decision == "deny":
        return f"Not opened in {app}: {reason}."
    if decision == "ask":
        return (f'Not opened in {app} yet: the user asked to OK each step in apps. To open it, call desktop_open with '
                f'app "{app}" and file "{path}" (it asks them first).')
    try:
        desktopctl.act("open", app, file=str(path))
    except Exception as e:  # DesktopError and anything the app throws: the file is saved either way
        return f"Couldn't open it in {app}: {e}. The file is saved."
    return f"It's open in {app}."


@skill
def make_pptx(title: str, slides: str, filename: str = "", subtitle: str = "", theme: str = "", open_in: str = "") -> str:
    """Create a designed slide deck (.pptx; Keynote and PowerPoint open it). Slides in markdown, separated by a line
    with ---: "# Slide title", then bullet points or a short paragraph, and optionally a last line "Notes: what the
    speaker says". A slide with 2-6 points like "- **Name**: what it is" shows them as cards. Only one slide in
    `slides` makes a single-page deck (the title on top, no separate title slide). theme: light, dark (stages,
    projectors) or vivid (colourful). open_in: the app to open it in, e.g. "Keynote", when the user asked for it there.

    Args:
        title: deck title (the top of a single-page deck, else the first slide)
        slides: the slides in markdown, separated by ---
        filename: optional file name (".pptx" is added)
        subtitle: optional subtitle under the title
        theme: "light" (white, clean), "dark" (navy, high contrast for stages and projectors) or "vivid" (colourful)
        open_in: optional app to open the deck in once it's saved, e.g. "Keynote" or "Microsoft PowerPoint"
    """
    from pptx import Presentation
    from pptx.util import Inches

    parts = [p.strip() for p in re.split(r"(?m)^\s*-{3,}\s*$", slides or "") if p.strip()]
    if not parts:
        return "Not created: no slides. Separate slides with a line containing ---."
    if len(parts) > 120:
        return "Not created: more than 120 slides."
    name, font = _slide_theme(theme), _slide_font()
    th = SLIDE_THEMES[name]
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    title_only = prs.slide_layouts[5]
    title = _plain(title or "")[:200]
    made: list[str] = []
    one = len(parts) == 1
    if not one:  # a title slide
        s = prs.slides.add_slide(prs.slide_layouts[0])
        _gradient(s.background.fill, th["hero"], 315)
        _box(s, 0.9, 2.35, 1.4, 0.09, th["accents"][1] if name == "light" else th["accents"][0])
        _title(s, 0.9, 2.6, 11.5, 1.7, title or " ", 54, th["hero_text"], font)
        _title(s, 0.9, 4.35, 11.5, 1.0, _plain(subtitle or f"{datetime.now():%B %Y}"), 24, th["hero_sub"], font,
               bold=False, idx=1)
        made.append(f'slide 1 "{title}": title slide on a gradient')
    for k, part in enumerate(parts):
        head, items, paras, notes = _parse_slide(part)
        s = prs.slides.add_slide(title_only)
        _gradient(s.background.fill, th["bg"], 270)
        if one:  # a single page: a header band with the title, then the content
            sub = _plain(subtitle) or _beyond(head, title)
            _gradient(_box(s, 0, 0, 13.333, 2.2, th["hero"][0]).fill, th["hero"], 0)
            _box(s, 0, 2.2, 13.333, 0.06, th["accents"][0])
            _title(s, 0.75, 0.42 if sub else 0.66, 11.83, 1.0, title or head or " ", 40, th["hero_text"], font)
            if sub:
                _words(s, 0.75, 1.36, 11.83, 0.7, [(sub, 20, th["hero_sub"], False)], font)
            what = _content(s, items, paras, 2.6, 7.05, th, font)
            made.append(f'slide 1 "{title or head}": a header band with the title{" and subtitle" if sub else ""}, {what}')
        else:
            _title(s, 0.75, 0.45, 11.83, 1.0, head or " ", 34, th["title"], font)
            _box(s, 0.78, 1.42, 1.1, 0.07, th["accents"][0])
            _words(s, 11.4, 6.85, 1.2, 0.4, [(str(k + 2), 12, th["muted"], False)], font)
            what = _content(s, items, paras, 1.8, 6.75, th, font)
            made.append(f'slide {k + 2} "{head}": {what}')
        if notes:
            s.notes_slide.notes_text_frame.text = "\n".join(notes)[:5000]
    prs.core_properties.title, prs.core_properties.author = title, "Argus"
    path = _unique(output_dir() / safe_name(filename or title, ".pptx"))
    try:
        prs.save(str(path))
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"PowerPoint failed: {type(e).__name__}: {e}"
    total = len(parts) + (0 if one else 1)
    out = (f"Saved the PowerPoint deck ({total} slide{'s' if total != 1 else ''}): "
           f"{str(path).replace(str(Path.home()), '~', 1)}\n"
           f"Design: the \"{name}\" theme ({th['about']}), font {font}.\n"
           + "\n".join(m[0].upper() + m[1:] + "." for m in made[:12]) + ("\n…" if len(made) > 12 else "")
           + "\nThat's all it contains: the text you wrote in this design. No pictures, logos, charts or icons "
             "(except any emoji you wrote).")
    if str(open_in or "").strip():
        out += "\n" + _open_in(str(open_in).strip(), path)
    return out + f"\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


# --------------------------------------------------------------------------- plain files (save_file)
# Text Argus writes for you: pages and games, notes, data. Nothing that runs code when double-clicked (scripts, apps,
# installers; desktopctl._RUNNABLE), so a file it saves can't do anything until you open it in a browser or an editor.
SAVE_EXT = {".html", ".htm", ".css", ".js", ".json", ".md", ".txt", ".csv", ".tsv", ".svg", ".xml", ".yaml", ".yml",
            ".toml", ".tex", ".srt", ".vtt"}
SAVE_FOLDERS = ("Downloads", "Desktop", "Documents")


def _save_folder(name: str) -> Path | None:
    """The folder the user asked for ("/download", "~/Desktop", "my documents folder"), or the Argus folder when they
    named none. None for any other folder."""
    raw = str(name or "").strip().replace("\\", "/")
    if not raw.strip("/.~ "):
        return output_dir()
    home = Path.home()
    exact = Path(raw).expanduser()
    for d in (output_dir(), *(home / f for f in SAVE_FOLDERS)):
        if exact == d:  # a full path, e.g. "/Users/me/Downloads"
            return d
    parts = [x for x in raw.lower().split("/") if x not in ("", "~", ".")]
    if parts[-2:] == ["documents", "argus"]:
        return output_dir()
    if len(parts) != 1:  # some other folder, or one inside these
        return None
    key = re.sub(r"^(my|the)\s+|\s+folder$", "", parts[0].strip())
    if key == "argus":
        return output_dir()
    for f in SAVE_FOLDERS:
        if key in (f.lower(), f.lower().rstrip("s")):  # "/download" means Downloads
            return home / f
    return None


def _save_target(filename: str, folder: str, correct: bool = False) -> Path | None:
    file = Path(str(filename or "").replace("\\", "/"))
    if not str(folder or "").strip() and str(file.parent) not in ("", "."):  # "~/Downloads/game.html": the folder is in the name
        folder = str(file.parent)
    if correct and not str(folder or "").strip():  # a corrected version goes where the first one went
        draft = _draft_of(safe_name(file.stem or "file", file.suffix.lower())) or _draft_of(file.name)
        if draft:
            return draft.parent
    return _save_folder(folder)


def save_outside(args_json: str) -> str:
    """For security.decide: the folder a save_file call writes to when that isn't Argus' own folder, else ""."""
    try:
        args = json.loads(args_json or "{}")
        where = _save_target(str(args.get("filename") or ""), str(args.get("folder") or ""), args.get("correct") is True)
        return where.name if where and where.resolve() != output_dir().resolve() else ""
    except (ValueError, AttributeError, OSError):
        return ""


LOOK_FIRST = ("The picture shows how it looks. Compare it with what the user asked for before you tell them it's done: is everything there, "
              "joined up, in proportion, on the page and recognisable? If not, save the whole corrected drawing as \"{name}\" with "
              "correct=true.")


def _file_kind(ext: str) -> str:
    return {".html": "web page", ".htm": "web page", ".svg": "image", ".md": "note", ".txt": "text file",
            ".csv": "table", ".tsv": "table", ".json": "data file"}.get(ext, "file")


# What save_file wrote just now: {file: {"name": the name it was asked for, "text", "n": how many versions, "at"}}. Only this
# may be corrected in place.
_DRAFTS: dict[Path, dict] = {}
DRAFT_FOR = 1800  # seconds, and only for the same request: later it's a file of yours, and a "corrected" one goes next to it


def _turn() -> str:
    from . import business

    return business.ctx().get("turn") or ""


def _draft_of(name: str, folder: Path | None = None) -> Path | None:
    """The draft that goes by this name, its own or the one it was asked to have. None when that could be two of them."""
    fits = [path for path, d in list(_DRAFTS.items()) if name in (path.name, d["name"]) and folder in (None, path.parent)
            and d["turn"] == _turn() and time.monotonic() - d["at"] < DRAFT_FOR]
    return fits[0] if len(fits) == 1 else None


def _write_new(folder: Path, name: str, text: str, correct: bool = False) -> Path:
    """Write the file: a new one, or, with `correct`, over the version Argus wrote itself and nobody has changed or opened since."""
    path = _draft_of(name, folder) if correct else None
    draft = _DRAFTS.pop(path, None) if path else None
    try:
        path = path if draft and path.read_text(encoding="utf-8") == draft["text"] else None
    except (OSError, UnicodeDecodeError):
        path = None
    if path:
        part = path.with_name(f".{path.name}.part")
        part.write_text(text, encoding="utf-8", newline="\n")
        part.replace(path)
    else:
        path = _unique(folder / name)
        with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x": never replaces a file, even one made a moment ago
            f.write(text)
        draft = None
    _DRAFTS[path] = {"name": draft["name"] if draft else name, "text": text, "n": draft["n"] + 1 if draft else 1, "at": time.monotonic(),
                     "turn": _turn()}
    while len(_DRAFTS) > 20:
        _DRAFTS.pop(next(iter(_DRAFTS)), None)
    return path


def _broken(svg: str) -> str:
    """What's wrong with this drawing's markup, or ""."""
    from xml.parsers import expat

    try:
        expat.ParserCreate().Parse(svg.encode(), True)
    except expat.ExpatError as e:
        return str(e)
    return "" if re.search(r"<(?:\w+:)?svg[\s>]", svg) else "there's no <svg> in it"


def _picture_of(drawing: Path) -> Path | None:
    """The drawing as a picture for the model to look at (and for the chat), or None where that can't be made."""
    import sys

    if sys.platform != "darwin":
        return None
    from . import macax

    folder = Path(_cfg()["data_dir"]) / "images"
    folder.mkdir(parents=True, exist_ok=True)
    out = _unique(folder / f"drawing-{drawing.stem[:40]}.png")
    try:
        return out if macax.draw(drawing, out) else None
    except Exception:  # noqa: BLE001 - the file is saved either way
        return None


@skill
def save_file(filename: str, content: str, folder: str = "", open_in: str = "", correct: bool = False) -> str:
    """Save text you wrote as a file on the user's computer and give them a link: a web page or small browser game
    (one self-contained .html file with its CSS and JavaScript inside, playable with keys or mouse, with a score and
    a restart), notes (.md, .txt), data (.csv, .json), an SVG and similar. Use it whenever the user wants a file, or
    you wrote a whole page or game they'll open, instead of asking them to copy code. It goes to their Argus folder,
    or Downloads, Desktop or Documents if they asked, and never overwrites a file of theirs. For a drawing (.svg) you get
    a picture of how it looks: check it, and correct what's wrong before you say it's done.

    Args:
        filename: the file name with its extension, e.g. "star-catcher.html"
        content: the whole file
        folder: leave it out, and the file goes to their Argus folder, where they look for what you made. "Downloads", "Desktop" or
            "Documents" only if the user named that folder
        open_in: optional app to open it in once it's saved, e.g. "Safari", when the user asked
        correct: true to put a corrected version in the place of the file you've just saved under this name
    """
    import sys

    from . import business, security

    text = str(content or "")
    fenced = re.fullmatch(r"\s*```[\w+.-]*[ \t]*\n(.*?)\n?```\s*", text, re.S)  # a model that wrapped the file in ```
    if fenced:
        text = fenced.group(1)
    if not text.strip():
        return "Not saved: the content is empty."
    if len(text) > MAX_CHARS:
        return f"Not saved: longer than {MAX_CHARS:,} characters."
    fname = Path(str(filename or "").replace("\\", "/")).name
    ext = Path(fname).suffix.lower()
    if not ext:  # a name without an extension: go by what the file is
        head = text.lstrip()[:200].lower()
        ext = ".html" if head.startswith(("<!doctype html", "<html")) else ".svg" if head.startswith("<svg") else ".txt"
    if ext not in SAVE_EXT:
        return (f"Not saved: Argus doesn't save {ext} files (files that run code when opened, or binary files). It "
                f"saves {', '.join(sorted(SAVE_EXT))}.")
    if ext == ".js" and sys.platform == "win32":
        return "Not saved: on Windows a .js file runs when it's double-clicked. Put the script inside an .html page."
    secret = security.find_secret(text)
    if secret:
        return f"Not saved: it contains something that looks like a secret ({secret})."
    where = _save_target(filename, folder, correct is True)
    if where is None:
        return (f"Not saved: Argus saves files in your Argus folder ({str(output_dir()).replace(str(Path.home()), '~', 1)}), "
                f"{', '.join(SAVE_FOLDERS[:-1])} or {SAVE_FOLDERS[-1]}.")
    if ext == ".svg" and _broken(text):
        return f"Not saved: the drawing is broken ({_broken(text)}). Correct it and save it again."
    name = safe_name(Path(fname).stem or "file", ext)
    note = ""
    try:
        path = _write_new(where, name, text, correct is True)
    except OSError as e:  # no such folder, or macOS hasn't let Argus use it yet
        if where.resolve() == output_dir().resolve():
            return f"Not saved: {type(e).__name__}: {e}"
        why = ("there's no such folder" if not where.is_dir() else
               "macOS hasn't let Argus use it yet (Settings → Desktop apps → Set up asks for it)" if sys.platform == "darwin"
               else "Argus can't write there")
        note = f"\nNot in {where.name}: {why}. Saved in your Argus folder instead."
        path = _write_new(output_dir(), name, text, correct is True)
    size = path.stat().st_size
    shown = str(path).replace(str(Path.home()), "~", 1)
    kind = _file_kind(ext)
    out = f"Saved {'an' if kind[0] in 'aeiou' else 'a'} {kind} ({f'{size / 1024:.0f} KB' if size >= 1024 else f'{size} bytes'}): {shown}{note}"
    app = str(open_in or "").strip()
    picture = _picture_of(path) if ext == ".svg" else None
    if picture:
        out += f"\nImage saved: {picture}"
    n = _DRAFTS.get(path, {}).get("n", 1)
    if picture and n < 4 and business.ctx().get("sees"):
        out += "\n" + LOOK_FIRST.format(name=path.name)
        if app and n < 2:  # better a minute later than half done
            app = ""
            out += (f'\nIt is not open in {open_in} yet. Once the picture is right, open it: desktop_open with app "{open_in}" and file "{path}". '
                    "A corrected version opens by itself.")
    if app:
        out += "\n" + _open_in(app, path)
        _DRAFTS.pop(path, None)  # it's in the user's hands now
    elif ext in (".html", ".htm"):
        out += "\nTo play or view it, double-click the file: it opens in the browser."
    if path.parent.resolve() == output_dir().resolve():
        out += f"\nDownload: [/api/files/{path.name}](/api/files/{path.name})"
    return out
