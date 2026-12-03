"""AI Exam Checker - prototype.

Run:  python app.py              (uses the scanner)
      python app.py --no-scanner (asks for image files instead)
"""
import os
import sys

import ai
import config
import grading
from exams import Exam, list_exams, load_syllabus, run_item_analysis as analyse
from scanner import Scanner


# ---------------------------------------------------------------- small helpers

def ask_yes(question, default=True):
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        a = input(f"\n>> {question} {hint} ").strip().lower()
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False


def line(char="-"):
    print(char * 64)


# ---------------------------------------------------------------- exam folders

def choose_exam():
    existing = list_exams()
    if existing:
        print("\nSaved exams:")
        for i, (d, _, n) in enumerate(existing, 1):
            print(f"  [{i}] {d}  ({n} students checked)")
        print("  [N] New exam")
        choice = input("\n>> Choose an exam: ").strip().lower()
        if choice.isdigit() and 1 <= int(choice) <= len(existing):
            return Exam(existing[int(choice) - 1][0])
    name = ""
    while not name:
        name = input("\n>> Name for this exam (e.g. Q1 Math 7-Rizal): ").strip()
    return Exam(name)


def scan_pages(scanner, folder, prefix):
    pages = []
    while True:
        page_no = len(pages) + 1
        path = os.path.join(folder, f"{prefix}_p{page_no}.jpg")
        print(f"\n  Page {page_no}")
        scanner.scan(path)
        pages.append(path)
        if not ask_yes("Scan more pages for this paper?", default=False):
            return pages


# ---------------------------------------------------------------- answer key

def print_key(key):
    line()
    print(f"  ANSWER KEY: {key.get('exam_title', '')}")
    line()
    for it in key["items"]:
        ans = it["answer"] + (f") {it['answer_text']}" if it.get("answer_text") else "")
        acc = f"  (also: {', '.join(it['accept'])})" if it.get("accept") else ""
        kind = "MC" if it["type"] == "multiple_choice" else "ID"
        print(f"  {it['item']:>2}. [{kind}] {ans}{acc}")
        print(f"       topic: {it['topic']}")
    line()


def edit_key(key, syllabus):
    topics = [t for u in syllabus["units"] for t in u["topics"]]
    while True:
        no = input("\n>> Item number to fix (Enter when done): ").strip()
        if not no:
            return key
        item = next((i for i in key["items"] if str(i["item"]) == no), None)
        if not item:
            print("  No such item.")
            continue
        new = input(f"  Correct answer [{item['answer']}]: ").strip()
        if new:
            item["answer"] = new.lower()[:1] if item["type"] == "multiple_choice" else new
        if item["type"] == "identification":
            acc = input(f"  Also accept, comma separated [{', '.join(item['accept'])}]: ").strip()
            if acc:
                item["accept"] = [a.strip() for a in acc.split(",") if a.strip()]
        print("  Topics:")
        for i, t in enumerate(topics, 1):
            print(f"    [{i}] {t}")
        t = input(f"  Topic number [keep '{item['topic']}']: ").strip()
        if t.isdigit() and 1 <= int(t) <= len(topics):
            item["topic"] = topics[int(t) - 1]
        print_key(key)


def scan_answer_key(exam, scanner, syllabus):
    print("\n=== STEP 1: ANSWER KEY ===")
    pages = scan_pages(scanner, exam.scans, "answer_key")
    print("\n  Reading the answer key with AI...")
    key = ai.read_answer_key(pages, syllabus)
    key["pages"] = pages
    print_key(key)
    if not ask_yes("Is this answer key correct?"):
        key = edit_key(key, syllabus)
    exam.save_key(key)
    print(f"  Answer key saved ({len(key['items'])} items).")
    return key


# ---------------------------------------------------------------- students

def print_results(name, section, results, score, total):
    line()
    print(f"  {name or '(no name)'}   {section}")
    line()
    for r in results:
        mark = "CORRECT" if r["correct"] else "WRONG  "
        flag = "  <- check" if r["unclear"] else ""
        by = "AI  " if r["checked_by"] == "AI" else "rule"
        ans = r["student_answer"] or "(blank)"
        print(f"  {r['item']:>2}. {mark} [{by}] read as: {ans:<28} {r['reason']}{flag}")
    line()
    print(f"  SCORE: {score} / {total}")
    line()


def check_student(exam, scanner, key):
    no = exam.next_student_no()
    print(f"\n=== STUDENT #{no} ===")
    pages = scan_pages(scanner, exam.scans, f"student_{no:03d}")

    print("\n  Reading the paper with AI...")
    try:
        read = ai.read_student_paper(pages, key)
    except Exception as e:
        print(f"  [AI] Could not read the paper: {e}")
        if ask_yes("Rescan this paper?"):
            return check_student(exam, scanner, key)
        return

    answered = sum(1 for a in read["answers"].values() if a["answer"])
    if answered < len(key["items"]) // 2:
        print(f"  Only {answered} answers were found. The scan may be crooked, dark or upside down.")
        if ask_yes("Rescan this paper?"):
            return check_student(exam, scanner, key)

    name, section = read["name"], read["section"]
    name_from_ai = bool(name)
    if not name:
        name = input("  No name found. Type the student's name: ").strip()

    print("  Checking answers...")
    results, score = grading.grade(key, read["answers"])
    print_results(name, section, results, score, len(key["items"]))

    # Teacher can fix anything the AI misread.
    while True:
        fix = input("\n>> Item number the AI misread (Enter if all correct): ").strip()
        if not fix:
            break
        if not fix.isdigit() or int(fix) not in {i["item"] for i in key["items"]}:
            print("  No such item.")
            continue
        new = input("  What the student actually wrote: ").strip()
        read["answers"][int(fix)] = {"answer": new, "unclear": False}
        results, score = grading.grade(key, read["answers"])
        print_results(name, section, results, score, len(key["items"]))

    if name_from_ai and not ask_yes(f"Is the name '{name}' correct?"):
        name = input("  Student name: ").strip()

    exam.save_student(no, name, section, results, score, pages)
    print(f"  Saved. {name}: {score}/{len(key['items'])}")


# ---------------------------------------------------------------- item analysis

def run_item_analysis(exam, key, syllabus):
    if not exam.students():
        print("  No student papers yet.")
        return
    print("\n=== ITEM ANALYSIS ===")
    stats, _, ai_error = analyse(exam, key, syllabus, progress=lambda m: print(f"  {m}"))
    print(f"  Mean {stats['mean_score']}/{stats['total_items']}  MPS {stats['mps']}%")
    if ai_error:
        print(f"  [AI] Analysis failed ({ai_error}). The PDF has the numbers only.")
    print(f"\n  PDF saved: {exam.pdf_path}")
    if sys.platform == "win32":
        os.startfile(exam.pdf_path)


# ---------------------------------------------------------------- main

def main():
    line("=")
    print("  AI EXAM CHECKER (prototype)")
    print(f"  Model: {config.MODEL}")
    line("=")

    problem = ai.check_ollama()
    if problem:
        print(f"\n  {problem}")
        sys.exit(1)

    syllabus = load_syllabus()
    use_scanner = "--no-scanner" not in sys.argv
    scanner = Scanner(config.SCAN_DPI, config.SCAN_GRAYSCALE, enabled=use_scanner,
                      name_hint=config.SCANNER_NAME)

    exam = choose_exam()
    key = exam.key
    if key and ask_yes("This exam already has an answer key. Use it?"):
        print_key(key)
    else:
        key = scan_answer_key(exam, scanner, syllabus)

    print("\n=== STEP 2: STUDENT PAPERS ===")
    if exam.students():
        print(f"  {len(exam.students())} papers already checked for this exam.")
    if not exam.students() or ask_yes("Scan more student papers?"):
        while True:
            check_student(exam, scanner, key)
            if not ask_yes("Scan the next student's paper?"):
                break

    if ask_yes("Done scanning? Conduct item analysis now?"):
        run_item_analysis(exam, key, syllabus)
    print("\n  Goodbye!")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Stopped. Everything checked so far is saved.")
