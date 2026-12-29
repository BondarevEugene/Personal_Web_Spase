"""Private, on-demand report exports; no stored copies or external transmission."""
from __future__ import annotations

import csv
import io
import re
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from portal.reporting_schema import SECTIONS, Period, Table

FONTS = Path(__file__).resolve().parents[1] / "omni_site" / "legal_fonts"


def display(value):
    if value is None:
        return "—"
    if isinstance(value, Decimal):
        return f"{value:,.2f}".replace(",", "\u202f").replace(".", ",")
    return str(value)


def csv_cell(value):
    # Keep typed negative numbers numeric while guarding all untrusted text.
    if value is None:
        return ""
    if isinstance(value, (int, Decimal)):
        return str(value)
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else text


def csv_bytes(period: Period, tables: list[Table]):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["Начало", "Конец", "Сформировано UTC", "Раздел", "Таблица", "Источник", "Методика",
                     "Строка", "Поле", "Значение"])
    for table in tables:
        meta = [period.first.isoformat(), period.last.isoformat(), period.now.isoformat(),
                SECTIONS[table.section], table.title, table.source, table.basis]
        if not table.rows:
            writer.writerow([*(csv_cell(value) for value in meta), 0, "Статус", "Нет записей"])
        for index, row in enumerate(table.rows, 1):
            for column, value in zip(table.columns, row, strict=True):
                writer.writerow([*(csv_cell(item) for item in meta), index, csv_cell(column), csv_cell(value)])
    return stream.getvalue().encode("utf-8-sig")


def xlsx_bytes(period: Period, tables: list[Table]):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    cover = workbook.active
    cover.title = "Оглавление"
    cover.append(["OmniFactory · Центр отчётности", period.label])
    cover.append(["Сформировано UTC", period.now.isoformat(), "Числа длиннее 15 значащих цифр сохранены точным текстом"])
    cover.append(["Раздел", "Таблица", "Источник", "Методика", "Лист"])
    cover.freeze_panes = "A4"
    for row in range(1, 4):
        for cell in cover[row]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = PatternFill("solid", fgColor="23374C")
    for index, table in enumerate(tables, 1):
        name = f"{index:02d} " + re.sub(r"[\\/:*?\[\]]", " ", table.title)[:26]
        ws = workbook.create_sheet(name)
        for col, value in enumerate((SECTIONS[table.section], table.title, table.source, table.basis, name), 1):
            cell = cover.cell(index + 3, col, value)
            cell.data_type = "s"
        for rownum, values in enumerate([(table.title, period.label), ("Источник", table.source),
                                         ("Методика", table.basis), ("Сформировано UTC", period.now.isoformat()),
                                         table.columns], 1):
            for col, value in enumerate(values, 1):
                cell = ws.cell(rownum, col, str(value))
                cell.data_type = "s"
                cell.font = Font(color="FFFFFF", bold=True)
                cell.fill = PatternFill("solid", fgColor="23374C")
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A6"
        # Source methodology must remain legible instead of clipping in one row.
        ws.merge_cells(start_row=2, start_column=2, end_row=2, end_column=max(2, len(table.columns)))
        ws.merge_cells(start_row=3, start_column=2, end_row=3, end_column=max(2, len(table.columns)))
        ws.row_dimensions[2].height = 32
        ws.row_dimensions[3].height = 50
        ws.row_dimensions[5].height = 32
        for rownum, row in enumerate(table.rows, 6):
            for col, value in enumerate(row, 1):
                cell = ws.cell(rownum, col, value)
                if isinstance(value, str):
                    # Explicitly typed string even if it resembles a formula.
                    cell.data_type = "s"
                if isinstance(value, (Decimal, int)) and len(str(abs(value)).replace(".", "").lstrip("0")) > 15:
                    # Excel has 15 significant-digit precision: retain exact high values as text.
                    cell.value = str(value)
                    cell.data_type = "s"
                elif isinstance(value, Decimal):
                    cell.number_format = "#,##0.0000" if value.as_tuple().exponent == -4 else "#,##0.00"
                elif isinstance(value, int):
                    cell.number_format = "#,##0"
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if rownum % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="E9F1F6")
        if table.rows:
            ws.auto_filter.ref = f"A5:{get_column_letter(len(table.columns))}{5 + len(table.rows)}"
        else:
            ws.cell(6, 1, "Нет записей")
        for col, heading in enumerate(table.columns, 1):
            maxlen = max([len(str(heading)), 12, *(len(display(row[col - 1])) for row in table.rows)])
            ws.column_dimensions[get_column_letter(col)].width = min(42, maxlen + 3)
        ws.column_dimensions["A"].width = max(24, ws.column_dimensions["A"].width)
        ws.column_dimensions["B"].width = max(25, ws.column_dimensions["B"].width)
        if table.title == "Что требует решения сегодня":
            # A useful action brief must be readable without resizing every row.
            for col, width in zip("ABCDEF", (21, 38, 62, 62, 62, 35), strict=True):
                ws.column_dimensions[col].width = width
            for rownum, row in enumerate(table.rows, 6):
                longest = max((len(str(v)) + width - 1) // width
                              for v, width in zip(row, (21, 38, 62, 62, 62, 35), strict=True))
                ws.row_dimensions[rownum].height = min(180, max(46, (longest + 2) * 16))
    for col, width in zip("ABCDE", (27, 42, 42, 90, 32), strict=True):
        cover.column_dimensions[col].width = width
    for index, row in enumerate(cover.iter_rows(min_row=4), 4):
        cover.row_dimensions[index].height = 45
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def pdf_bytes(period: Period, tables: list[Table], title: str):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        LongTable,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        TableStyle,
    )

    for name, path in (("OmniReport", "DejaVuSans.ttf"), ("OmniReportBold", "DejaVuSans-Bold.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(FONTS / path)))
    output = io.BytesIO()
    dimensions = landscape(A4)
    doc = SimpleDocTemplate(output, pagesize=dimensions, leftMargin=34, rightMargin=34,
                            topMargin=45, bottomMargin=37, title=title, author="OmniFactory")
    font = "OmniReport"
    h1 = ParagraphStyle("h1", fontName="OmniReportBold", fontSize=21, leading=25, textColor=colors.HexColor("#23374c"))
    h2 = ParagraphStyle("h2", fontName="OmniReportBold", fontSize=13, leading=16,
                        spaceBefore=11, spaceAfter=5, textColor=colors.HexColor("#23374c"), keepWithNext=True)
    note = ParagraphStyle("note", fontName=font, fontSize=8, leading=11, textColor=colors.HexColor("#52657a"),
                          spaceAfter=6, keepWithNext=True)
    body = ParagraphStyle("body", fontName=font, fontSize=8, leading=11, splitLongWords=True)
    heading = ParagraphStyle("heading", parent=body, fontName="OmniReportBold", textColor=colors.white)
    normal = lambda x: Paragraph(escape(display(x)), body)
    story = [Paragraph(escape(title), h1), Spacer(1, 4), Paragraph(escape(period.label), note),
             Paragraph(escape("Сформировано: " + period.now.isoformat()), note)]
    for table in tables:
        story.append(Paragraph(escape(f"{SECTIONS[table.section]} / {table.title}"), h2))
        story.append(Paragraph(escape(f"Источник: {table.source}. {table.basis}"), note))
        if not table.rows:
            story.append(normal("Нет записей"))
            continue
        # Wide tables split into readable sets with their first identifying
        # column repeated; headings and row order stay identical in each part.
        identifiers = [0] + [index for index, column in enumerate(table.columns[1:], 1)
                             if column in {"Книга", "Месяц", "Валюта", "Направление учёта", "Период"}]
        remaining = [index for index in range(len(table.columns)) if index not in identifiers]
        step = max(1, 7 - len(identifiers))
        groups = [list(range(len(table.columns)))] if len(table.columns) <= 7 else [
            identifiers + remaining[index:index + step] for index in range(0, len(remaining), step)]
        for part, group in enumerate(groups, 1):
            if part > 1:
                story.append(Paragraph(escape(f"{table.title} · продолжение ({part}/{len(groups)})"), note))
            data = [[Paragraph(escape(table.columns[col]), heading) for col in group]]
            data += [[normal(row[col]) for col in group] for row in table.rows]
            weights = [1.6, *([1] * (len(group) - 1))]
            width = dimensions[0] - doc.leftMargin - doc.rightMargin
            grid = LongTable(data, colWidths=[w / sum(weights) * width for w in weights], repeatRows=1, hAlign="LEFT")
            grid.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#23374c")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#edf3f7")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#a5bacb")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            story.extend((grid, Spacer(1, 7)))

    def page_frame(canvas, document):
        canvas.setStrokeColor(colors.HexColor("#819caa"))
        canvas.line(34, dimensions[1] - 30, dimensions[0] - 34, dimensions[1] - 30)
        canvas.setFont("OmniReportBold", 8)
        canvas.setFillColor(colors.HexColor("#23374c"))
        canvas.drawString(34, dimensions[1] - 21, "OMNIFACTORY / ВНУТРЕННИЙ ОТЧЁТ")
        canvas.setFont(font, 8)
        canvas.drawString(34, 18, "Конфиденциально · не налоговая декларация")
        canvas.drawRightString(dimensions[0] - 34, 18, f"Страница {document.page}")

    doc.build(story, onFirstPage=page_frame, onLaterPages=page_frame)
    return output.getvalue()
