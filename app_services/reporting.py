from dataclasses import dataclass
from typing import List
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

@dataclass
class PdfRow:
    date: str
    producer: str
    action: str
    source: str
    target: str
    qty: str
    details: str

def generate_pdf(path: str, title: str, rows: List[PdfRow]) -> None:
    c = canvas.Canvas(path, pagesize=A4)
    w, h = A4

    y = h - 50
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, y, title)
    y -= 25

    c.setFont("Helvetica", 10)
    c.drawString(50, y, f"Total de ações: {len(rows)}")
    y -= 25

    def new_page():
        nonlocal y
        c.showPage()
        y = h - 50
        c.setFont("Helvetica-Bold", 12)
        c.drawString(50, y, title)
        y -= 25
        c.setFont("Helvetica", 9)

    c.setFont("Helvetica", 9)

    for r in rows:
        block = [
            f"{r.date} | {r.producer}",
            f"{r.source} -> {r.action} {r.qty} -> {r.target}".strip(),
        ]
        if r.details:
            for ln in r.details.splitlines():
                if ln.strip():
                    block.append(f" - {ln.strip()}")

        for line in block:
            if y < 60:
                new_page()
            c.drawString(50, y, line[:120])
            y -= 12
        y -= 8

    c.save()
