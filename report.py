"""Builds the item analysis PDF."""
from datetime import date

from fpdf import FPDF
from fpdf.fonts import FontFace

import config

_REPLACE = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
            "…": "...", "≤": "<=", "≥": ">=", "×": "x", "−": "-"}


def clean(text):
    text = str(text if text is not None else "")
    for a, b in _REPLACE.items():
        text = text.replace(a, b)
    return text.encode("latin-1", "replace").decode("latin-1")


HEADER = FontFace(emphasis="BOLD", fill_color=(225, 232, 240))


class Report(FPDF):
    def header(self):
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120)
        self.cell(0, 5, "AI Exam Checker - Item Analysis", align="R")
        self.ln(7)
        self.set_text_color(0)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120)
        self.cell(0, 5, f"Page {self.page_no()}", align="C")

    def h1(self, text):
        self.set_font("Helvetica", "B", 16)
        self.multi_cell(0, 8, clean(text))
        self.ln(1)

    def h2(self, text):
        self.ln(3)
        self.set_font("Helvetica", "B", 12)
        self.set_text_color(30, 60, 110)
        self.cell(0, 7, clean(text), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)
        self.ln(1)

    def para(self, text, size=10):
        self.set_font("Helvetica", "", size)
        self.multi_cell(0, 5, clean(text))
        self.ln(1)

    def grid(self, headers, rows, widths, align=None):
        self.set_font("Helvetica", "", 9)
        self.set_fill_color(255, 255, 255)
        with self.table(col_widths=widths, headings_style=HEADER, line_height=5,
                           text_align=align or "LEFT", first_row_as_headings=True) as t:
            r = t.row()
            for h in headers:
                r.cell(clean(h))
            for row in rows:
                r = t.row()
                for v in row:
                    r.cell(clean(v))
        self.ln(2)

    def difficulty_chart(self, items):
        """Simple bar chart: share of students correct per item."""
        x0, y0 = self.l_margin + 10, self.get_y() + 2
        w, h = self.epw - 15, 45
        if self.get_y() + h + 15 > self.h - self.b_margin:
            self.add_page()
            y0 = self.get_y() + 2
        self.set_font("Helvetica", "", 7)
        self.set_draw_color(200)
        for frac in (0, 0.25, 0.5, 0.75, 1.0):
            y = y0 + h - frac * h
            self.line(x0, y, x0 + w, y)
            self.set_xy(x0 - 10, y - 2)
            self.cell(9, 4, f"{int(frac * 100)}%", align="R")
        n = len(items)
        slot = w / max(n, 1)
        bar = slot * 0.6
        for i, it in enumerate(items):
            p = it["difficulty"]
            color = (214, 96, 77) if p < 0.25 else (90, 140, 200) if p <= 0.75 else (95, 170, 110)
            self.set_fill_color(*color)
            bx = x0 + i * slot + (slot - bar) / 2
            self.rect(bx, y0 + h - p * h, bar, p * h, style="F")
            self.set_xy(x0 + i * slot, y0 + h + 1)
            self.cell(slot, 4, str(it["item"]), align="C")
        self.set_xy(self.l_margin, y0 + h + 6)
        self.set_font("Helvetica", "I", 8)
        self.cell(0, 4, "Percent of students correct per item. Red = difficult (<25%), blue = average, green = easy (>75%).",
                  align="C", new_x="LMARGIN", new_y="NEXT")
        self.ln(2)


def build(path, exam_name, key, students, stats, ai_text):
    pdf = Report(format="A4")
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()

    title = key.get("exam_title") or exam_name
    pdf.h1(f"Item Analysis: {title}")
    pdf.para(f"Date: {date.today().isoformat()}    Students: {stats['students']}    "
             f"Items: {stats['total_items']}    Checked by: {config.MODEL} (Ollama)", 9)

    pdf.h2("Class Summary")
    pdf.grid(["Mean score", "MPS", "Highest", "Lowest", "Upper/lower group size"],
              [[f"{stats['mean_score']} / {stats['total_items']}", f"{stats['mps']}%",
                stats["highest"], stats["lowest"], stats["group_size"] or "n/a (fewer than 4 students)"]],
              (30, 20, 20, 20, 60), "CENTER")
    if ai_text:
        pdf.para(ai_text.get("summary", ""))

    pdf.h2("Difficulty per Item")
    pdf.difficulty_chart(stats["items"])

    decisions = {i["item"]: i for i in (ai_text or {}).get("items", [])}
    pdf.h2("Item Analysis")
    rows = []
    for it in stats["items"]:
        d = it["discrimination"]
        rows.append([it["item"], it["topic"], f"{it['correct']}/{stats['students']}",
                     f"{it['difficulty']:.2f}", it["difficulty_label"],
                     "-" if d is None else f"{d:.2f}", it["discrimination_label"],
                     decisions.get(it["item"], {}).get("decision", "-")])
    pdf.grid(["#", "Topic", "Correct", "p", "Difficulty", "D", "Discrim.", "Decision"],
              rows, (8, 62, 16, 12, 20, 12, 22, 20))

    mc = [it for it in stats["items"] if "choices" in it]
    if mc:
        pdf.h2("Distractor Analysis (Multiple Choice)")
        rows = []
        for it in mc:
            c = it["choices"]
            cells = [f"{c[l]}*" if l == it["key"] else str(c[l]) for l in "abcd"]
            rows.append([it["item"], it["key"]] + cells + [c["blank/other"]])
        pdf.grid(["#", "Key", "a", "b", "c", "d", "Blank/other"], rows,
                  (12, 16, 20, 20, 20, 20, 30), "CENTER")
        pdf.para("* = correct answer. Numbers are how many students chose each option.", 8)

    if decisions:
        pdf.h2("AI Remarks per Item")
        pdf.grid(["#", "Remark", "Decision"],
                  [[i, decisions[i]["remark"], decisions[i]["decision"]] for i in sorted(decisions)],
                  (10, 150, 22))

    topic_remarks = {t["topic"]: t["remark"] for t in (ai_text or {}).get("topics", [])}
    pdf.h2("Mastery by Syllabus Topic")
    pdf.grid(["Topic", "Items", "Mastery", "AI remark"],
              [[t["topic"], ", ".join(map(str, t["items"])), f"{t['mastery_pct']}%",
                topic_remarks.get(t["topic"], "")] for t in stats["topics"]],
              (55, 18, 20, 89))

    recs = (ai_text or {}).get("recommendations", [])
    if recs:
        pdf.h2("Recommendations")
        for i, r in enumerate(recs, 1):
            pdf.para(f"{i}. {r}")

    pdf.h2("Student Scores")
    rows = [[s.get("name") or "(no name)", s.get("section", ""), f"{s['score']}/{stats['total_items']}",
             f"{round(100 * s['score'] / stats['total_items'])}%"]
            for s in sorted(students, key=lambda s: (s.get("name") or "").lower())]
    pdf.grid(["Name", "Section", "Score", "Percent"], rows, (80, 40, 30, 30))

    pdf.output(path)
    return path
