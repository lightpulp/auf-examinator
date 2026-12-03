"""Exam folders and JSON files. Shared by the UI (ui.py) and the terminal app (app.py).

data/<exam>/key.json, scans/*.jpg, students/NNN_name.json, item_analysis.json, Item Analysis - <exam>.pdf
"""
import json
import os
import re
from datetime import datetime

import ai
import analysis
import config
import report


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_") or "student"


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_syllabus():
    return load_json(config.SYLLABUS_FILE)


def topic_names(syllabus):
    return [t for unit in syllabus["units"] for t in unit["topics"]]


class Exam:
    def __init__(self, name):
        self.name = slug(name)
        self.dir = os.path.join(config.DATA_DIR, self.name)
        self.scans = os.path.join(self.dir, "scans")
        self.students_dir = os.path.join(self.dir, "students")
        os.makedirs(self.scans, exist_ok=True)
        os.makedirs(self.students_dir, exist_ok=True)
        self.key_path = os.path.join(self.dir, "key.json")
        self.analysis_path = os.path.join(self.dir, "item_analysis.json")
        self.pdf_path = os.path.join(self.dir, f"Item Analysis - {self.name}.pdf")

    @property
    def key(self):
        return load_json(self.key_path)

    def save_key(self, key):
        save_json(self.key_path, key)

    def _student_files(self):
        return sorted(f for f in os.listdir(self.students_dir) if f.endswith(".json"))

    def students(self):
        return [load_json(os.path.join(self.students_dir, f)) for f in self._student_files()]

    def next_student_no(self):
        nums = [int(f[:3]) for f in self._student_files() if f[:3].isdigit()]
        return max(nums, default=0) + 1

    def save_student(self, no, name, section, results, score, pages):
        record = {
            "student_no": no, "name": name, "section": section,
            "score": score, "total": len(results),
            "results": results, "pages": pages,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }
        for f in self._student_files():          # re-saving the same student number replaces it
            if f.startswith(f"{no:03d}_"):
                os.remove(os.path.join(self.students_dir, f))
        save_json(os.path.join(self.students_dir, f"{no:03d}_{slug(name)}.json"), record)
        return record

    def delete_student(self, no):
        for f in self._student_files():
            if f.startswith(f"{no:03d}_"):
                os.remove(os.path.join(self.students_dir, f))

    def load_analysis(self):
        return load_json(self.analysis_path)


def list_exams():
    """[(name, has_key, papers_checked)] for every saved exam."""
    if not os.path.isdir(config.DATA_DIR):
        return []
    out = []
    for d in sorted(os.listdir(config.DATA_DIR)):
        path = os.path.join(config.DATA_DIR, d)
        if not os.path.isdir(path):
            continue
        students = os.path.join(path, "students")
        n = len([f for f in os.listdir(students) if f.endswith(".json")]) if os.path.isdir(students) else 0
        out.append((d, os.path.exists(os.path.join(path, "key.json")), n))
    return out


def run_item_analysis(exam, key, syllabus, progress=print):
    """Count the statistics, ask the AI to interpret them, save JSON and PDF.

    Returns (stats, ai_text, ai_error). ai_text is {} if the AI failed; the PDF then has numbers only.
    """
    students = exam.students()
    progress(f"Counting difficulty, discrimination and distractors for {len(students)} papers...")
    stats = analysis.compute(key, students)
    progress("The AI is writing the analysis (this can take a few minutes)...")
    ai_error = None
    try:
        ai_text = ai.write_item_analysis(stats, syllabus, key)
    except Exception as e:
        ai_text, ai_error = {}, str(e)
    save_json(exam.analysis_path, {"stats": stats, "ai": ai_text,
                                   "created_at": datetime.now().isoformat(timespec="seconds")})
    progress("Building the PDF...")
    report.build(exam.pdf_path, exam.name, key, students, stats, ai_text)
    return stats, ai_text, ai_error
