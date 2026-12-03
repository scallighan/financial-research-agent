from html import escape
from io import BytesIO
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    LongTable,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

from .models import Run

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
for name, filename in (
    ("Research", "DejaVuSans.ttf"),
    ("ResearchBold", "DejaVuSans-Bold.ttf"),
    ("ResearchItalic", "DejaVuSans-Oblique.ttf"),
    ("ResearchBoldItalic", "DejaVuSans-BoldOblique.ttf"),
    ("ResearchCode", "DejaVuSansMono.ttf"),
):
    pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / filename)))
pdfmetrics.registerFontFamily(
    "Research",
    normal="Research",
    bold="ResearchBold",
    italic="ResearchItalic",
    boldItalic="ResearchBoldItalic",
)


def inline_markup(tokens: list[Token]) -> str:
    parts: list[str] = []
    links: list[bool] = []
    for token in tokens:
        if token.type == "link_open":
            href = str(token.attrGet("href") or "")
            allowed = href.lower().startswith(("https://", "http://"))
            links.append(allowed)
            if allowed:
                parts.append(f'<link href="{escape(href, quote=True)}" color="#145da0"><u>')
        elif token.type == "link_close":
            if links.pop():
                parts.append("</u></link>")
        elif token.type in ("strong_open", "strong_close", "em_open", "em_close", "s_open", "s_close"):
            tag = "b" if token.type.startswith("strong") else "i" if token.type.startswith("em") else "strike"
            parts.append(f"<{'/' if token.type.endswith('close') else ''}{tag}>")
        elif token.type == "code_inline":
            parts.append(f'<font name="ResearchCode">{escape(token.content)}</font>')
        elif token.type in ("softbreak", "hardbreak"):
            parts.append("<br/>" if token.type == "hardbreak" else " ")
        else:
            parts.append(escape(token.content))
    return "".join(parts)


def build_report_pdf(run: Run) -> bytes:
    body = ParagraphStyle(
        "Body",
        fontName="Research",
        fontSize=9,
        leading=14,
        spaceAfter=8,
        textColor=colors.HexColor("#172b3a"),
        splitLongWords=True,
    )
    heading = ParagraphStyle(
        "Heading",
        parent=body,
        fontName="ResearchBold",
        fontSize=14,
        leading=19,
        spaceBefore=14,
        spaceAfter=8,
        keepWithNext=True,
    )
    cell = ParagraphStyle("Cell", parent=body, fontSize=8, leading=11, spaceAfter=0)
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=42,
        leftMargin=42,
        topMargin=50,
        bottomMargin=45,
        title=run.plan.title,
        author="Financial Research",
    )
    story: list[Flowable] = [
        Paragraph(escape(run.plan.title), heading),
        Paragraph(f"Tickers: {escape(', '.join(run.request.tickers) or 'Not specified')}", body),
        Paragraph("Original research objective", heading),
        Paragraph(escape(run.request.objective).replace("\n", "<br/>"), body),
        HRFlowable(width="100%", color=colors.HexColor("#ccd9e5"), spaceAfter=10),
    ]
    tokens = (
        MarkdownIt("commonmark", {"html": False, "linkify": True})
        .enable(["table", "strikethrough", "linkify"])
        .parse(run.results[run.plan.steps[-1].id].text)
    )
    lists: list[int | None] = []
    bullet: str | None = None
    quote_depth = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.type in ("heading_open", "paragraph_open"):
            style = body
            if token.type == "heading_open":
                level = int(token.tag[1:])
                style = ParagraphStyle(
                    "Section",
                    parent=heading,
                    fontSize=max(10, 18 - 2 * level),
                    leading=max(15, 23 - 2 * level),
                )
            style = ParagraphStyle(
                "Indented",
                parent=style,
                leftIndent=16 * len(lists) + 12 * quote_depth,
                bulletIndent=16 * max(0, len(lists) - 1),
                bulletFontName="Research",
            )
            story.append(Paragraph(inline_markup(tokens[index + 1].children or []), style, bulletText=bullet))
            bullet = None
            index += 2
        elif token.type in ("bullet_list_open", "ordered_list_open"):
            lists.append(int(token.attrGet("start") or 1) if token.type == "ordered_list_open" else None)
        elif token.type in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif token.type == "list_item_open":
            counter = lists[-1]
            bullet = "\u2022" if counter is None else f"{counter}."
            if counter is not None:
                lists[-1] = counter + 1
        elif token.type == "blockquote_open":
            quote_depth += 1
        elif token.type == "blockquote_close":
            quote_depth -= 1
        elif token.type in ("fence", "code_block"):
            code = ParagraphStyle("Code", parent=body, fontName="ResearchCode", fontSize=8, leading=11)
            story.append(Preformatted(token.content, code, maxLineLength=85))
        elif token.type == "hr":
            story.append(HRFlowable(width="100%", color=colors.HexColor("#ccd9e5"), spaceAfter=10))
        elif token.type == "table_open":
            rows: list[list[Paragraph]] = []
            index += 1
            while tokens[index].type != "table_close":
                if tokens[index].type == "tr_open":
                    rows.append([])
                elif tokens[index].type == "inline":
                    rows[-1].append(Paragraph(inline_markup(tokens[index].children or []), cell))
                index += 1
            table = LongTable(
                rows,
                colWidths=[document.width / len(rows[0])] * len(rows[0]),
                repeatRows=1,
                splitInRow=1,
                hAlign="LEFT",
            )
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5eef7")),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#ccd9e5")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 7),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ]
                )
            )
            story.extend([table, Spacer(1, 10)])
        index += 1

    def page_footer(canvas: Canvas, doc: SimpleDocTemplate) -> None:
        canvas.saveState()
        canvas.setFont("Research", 8)
        canvas.setFillColor(colors.HexColor("#516779"))
        canvas.drawString(doc.leftMargin, 25, "Financial Research")
        canvas.drawRightString(A4[0] - doc.rightMargin, 25, f"Page {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=page_footer, onLaterPages=page_footer)
    return buffer.getvalue()
