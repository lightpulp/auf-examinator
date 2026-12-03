"""AI Exam Checker: local web UI for the teacher.

Run:  streamlit run ui.py      (or double-click start.bat)

Streamlit re-runs this whole file on every click. Anything that must survive a click
is kept in st.session_state (S below). Nothing leaves this computer.
"""
import os
import time
from contextlib import contextmanager

import pandas as pd
import streamlit as st

import ai
import config
import grading
import scanner
from exams import Exam, list_exams, load_syllabus, run_item_analysis, slug, topic_names

st.set_page_config(page_title="AI Exam Checker", page_icon="📝", layout="wide")
S = st.session_state

PAGES = ["Home", "Answer key", "Check papers", "Item analysis"]
TYPE_LABEL = {"multiple_choice": "Multiple choice", "identification": "Identification"}
TYPE_VALUE = {v: k for k, v in TYPE_LABEL.items()}
UNCLEAR_STYLE = "background-color: rgba(255, 193, 7, 0.25)"
IMAGE_TYPES = ["jpg", "jpeg", "png", "bmp", "tif", "tiff", "webp"]

DEFAULTS = {
    "page": "Home", "exam": None,
    "key_pages": [], "key_draft": None, "key_ver": 0,     # answer key being scanned / edited
    "stu_pages": [], "stu": None, "stu_ver": 0,           # current student paper
    "upload_ver": 0, "flash": [],
    "live_view": False, "read_think": config.READ_THINK, "ai_log": [],
}
for _k, _v in DEFAULTS.items():
    if _k not in S:
        S[_k] = list(_v) if isinstance(_v, list) else _v
if "nav_to" in S:                       # page change asked for during the last run
    S.page = S.pop("nav_to")


# ---------------------------------------------------------------- small helpers

def go(page):
    S.nav_to = page
    st.rerun()


def flash(kind, msg):
    """Show a message after the next rerun (st.success / info / warning / error)."""
    S.flash.append((kind, msg))


def show_flash():
    for kind, msg in S.flash:
        getattr(st, kind)(msg)
    S.flash = []


def cell(v):
    """A table cell as clean text ('' for empty/NaN)."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v).strip()


def key_text(k):
    text = k["answer"] + (f") {k['answer_text']}" if k.get("answer_text") else "")
    if k.get("accept"):
        text += f"  (also: {', '.join(k['accept'])})"
    return text


def open_exam(name):
    exam = Exam(name)
    for k in ("key_pages", "stu_pages"):
        S[k] = []
    S.key_draft = S.stu = None
    S.key_ver += 1
    S.stu_ver += 1
    S.exam = exam.name
    go("Check papers" if exam.key else "Answer key")


# ---------------------------------------------------------------- AI live output

@contextmanager
def ai_watch():
    """Wrap AI calls with this. If 'Show AI live output' is on, a box shows what the model
    writes (its thinking and its answer) while it works. The full text is kept in S.ai_log."""
    calls = []
    S.ai_log = calls
    if not S.live_view:
        with ai.live_output(lambda event, text: _log(calls, event, text)):
            yield
        return

    with st.container(border=True):
        st.caption("🧠 AI live output")
        area = st.empty()
    last = [0.0]

    def render(force=False):
        now = time.monotonic()
        if not force and now - last[0] < 0.3:      # redraw at most ~3 times a second
            return
        last[0] = now
        with area.container():
            for c in calls:
                words = len((c["thinking"] + " " + c["content"]).split())
                secs = int((c["end"] or now) - c["start"])
                st.markdown(f"**{c['label']}** · {secs} s · {words} words")
                if not c["thinking"] and not c["content"]:
                    st.caption("Waiting for the first words... the model may be loading or looking at the "
                               "image. On a slow PC this can take a minute or more.")
                if c["thinking"]:
                    st.caption("Thinking:")
                    st.code(_tail(c["thinking"]), language=None, wrap_lines=True)
                if c["content"]:
                    st.caption("Answer:")
                    st.code(_tail(c["content"]), language="json", wrap_lines=True)

    def handler(event, text):
        _log(calls, event, text)
        render(force=event == "start")

    with ai.live_output(handler):
        yield
    render(force=True)


def _log(calls, event, text):
    now = time.monotonic()
    if event == "start":
        if calls:
            calls[-1]["end"] = calls[-1]["end"] or now
        calls.append({"label": text, "thinking": "", "content": "", "start": now, "end": None})
    elif calls:
        calls[-1][event] += text


def _tail(text, n=2500):
    return text if len(text) <= n else "..." + text[-n:]


def show_ai_log():
    if not S.ai_log:
        return
    with st.expander("🧠 Last AI output (full text)"):
        for c in S.ai_log:
            st.markdown(f"**{c['label']}**")
            if c["thinking"]:
                st.caption("Thinking:")
                st.code(c["thinking"], language=None, wrap_lines=True)
            st.caption("Answer:")
            st.code(c["content"] or "(nothing)", language="json", wrap_lines=True)


@st.cache_data(ttl=30, show_spinner=False)
def ollama_problem():
    return ai.check_ollama()


@st.cache_data(ttl=30, show_spinner=False)
def scanner_name():
    return scanner.find_scanner(config.SCANNER_NAME)


# ---------------------------------------------------------------- scanning / uploading pages

def new_page_path(folder, prefix, pages):
    n = 1
    while os.path.join(folder, f"{prefix}_p{n}.jpg") in pages:
        n += 1
    return os.path.join(folder, f"{prefix}_p{n}.jpg")


def capture(state_key, folder, prefix):
    """Page previews + 'Scan page' button + upload box. Pages are kept in S[state_key]."""
    pages = S[state_key]
    if pages:
        cols = st.columns(4)
        for i, p in enumerate(pages):
            with cols[i % 4]:
                st.image(p, caption=f"Page {i + 1}", width="stretch")
                if st.button("Remove", key=f"rm_{state_key}_{i}"):
                    pages.pop(i)
                    st.rerun()

    left, right = st.columns([1, 2])
    with left:
        st.caption("Put the page **face down** on the scanner glass and close the lid.")
        label = "🖨️ Scan another page" if pages else "🖨️ Scan page"
        if st.button(label, key=f"scan_{state_key}", disabled=not scanner_name()):
            path = new_page_path(folder, prefix, pages)
            info = None
            with st.spinner("Scanning... keep the lid closed."):
                try:
                    info = scanner.scan_page(path, config.SCAN_DPI, config.SCAN_GRAYSCALE, config.SCANNER_NAME)
                except scanner.ScanError as e:
                    st.error(str(e))
            if info:
                pages.append(path)
                if info["notes"] or info["mode"] != scanner.ATTEMPTS[0][0]:
                    flash("info", f"Scanned using {info['mode']}. " + "; ".join(info["notes"]))
                st.rerun()
        if not scanner_name():
            st.caption("No scanner found: use the upload box, or turn the scanner on and click "
                       "**Check again** in the sidebar.")
    with right:
        files = st.file_uploader("...or upload scans or photos", type=IMAGE_TYPES,
                                 accept_multiple_files=True, key=f"up_{state_key}_{S.upload_ver}")
        if files:
            for f in files:
                path = new_page_path(folder, prefix, pages)
                try:
                    scanner.save_as_jpeg(f, path, config.SCAN_GRAYSCALE)
                    pages.append(path)
                except Exception as e:
                    flash("error", f"Could not open {f.name}: {e}")
            S.upload_ver += 1       # new uploader key = empty box, so files are not added twice
            st.rerun()


# ---------------------------------------------------------------- home

def page_home():
    st.header("📝 AI Exam Checker")
    st.write("Scan the answer key, check the students' papers one by one, then get an item analysis PDF.")
    problem = ollama_problem()
    if problem:
        st.error(f"**The AI is not ready.** {problem}\n\nStart the Ollama app (llama icon in the system "
                 "tray), then click **Check again** in the sidebar.")

    left, right = st.columns(2)
    with left:
        st.subheader("New exam")
        with st.form("new_exam", clear_on_submit=True):
            name = st.text_input("Exam name", placeholder="e.g. Q1 Math 7-Rizal")
            if st.form_submit_button("Create exam", type="primary"):
                if not name.strip():
                    st.error("Type a name for the exam.")
                elif os.path.isdir(os.path.join(config.DATA_DIR, slug(name))):
                    st.error("An exam with this name already exists. Open it from the list.")
                else:
                    open_exam(name)
    with right:
        st.subheader("Saved exams")
        exams = list_exams()
        if not exams:
            st.caption("None yet.")
        for name, has_key, n in exams:
            a, b = st.columns([4, 1])
            a.markdown(f"**{name}**  \n{'✅ answer key saved' if has_key else '⚠️ no answer key yet'}"
                       f" · {n} paper(s) checked")
            if b.button("Open", key=f"open_{name}"):
                open_exam(name)


# ---------------------------------------------------------------- answer key

def page_key(exam, syllabus):
    st.header("Step 1 · Answer key")
    saved = exam.key
    if S.key_draft is None and saved:
        S.key_draft = saved

    with st.expander("Scan the answer key" + (" again" if saved else ""), expanded=not saved):
        capture("key_pages", exam.scans, "answer_key")
        if S.key_pages and st.button("🤖 Read key with AI", type="primary", disabled=bool(ollama_problem())):
            draft = None
            with st.spinner("The AI is reading the answer key... this can take 10 seconds to 2 minutes."), ai_watch():
                try:
                    draft = ai.read_answer_key(S.key_pages, syllabus, think=S.read_think)
                except Exception as e:
                    st.error(f"The AI could not read the key: {e}")
            if draft:
                draft["pages"] = list(S.key_pages)
                S.key_draft = draft
                S.key_ver += 1
                flash("success", f"The AI found {len(draft['items'])} items. Check them below, "
                                 "fix anything wrong, then click **Save key**.")
                st.rerun()

    if S.key_draft:
        key_editor(exam, syllabus, saved)


def key_editor(exam, syllabus, saved):
    draft = S.key_draft
    topics = topic_names(syllabus)
    st.subheader("Check the answer key")
    if draft != saved:
        st.info("Not saved yet.")
    title = st.text_input("Exam title", draft.get("exam_title", ""), key=f"title_{S.key_ver}")
    columns = ["Item", "Type", "Answer", "Option text", "Also accept", "Topic"]
    df = pd.DataFrame([{
        "Item": it["item"], "Type": TYPE_LABEL.get(it["type"], it["type"]), "Answer": it["answer"],
        "Option text": it.get("answer_text", ""), "Also accept": ", ".join(it.get("accept", [])),
        "Topic": it["topic"],
    } for it in draft["items"]], columns=columns)
    edited = st.data_editor(
        df, key=f"key_editor_{S.key_ver}", num_rows="dynamic", hide_index=True,
        column_config={
            "Item": st.column_config.NumberColumn(min_value=1, step=1, width="small"),
            "Type": st.column_config.SelectboxColumn(options=list(TYPE_VALUE), width="medium"),
            "Answer": st.column_config.TextColumn(help="Multiple choice: the letter only (a-d)."),
            "Option text": st.column_config.TextColumn(help="Multiple choice: the text of the correct option."),
            "Also accept": st.column_config.TextColumn(
                help="Identification: other answers to accept, separated by commas."),
            "Topic": st.column_config.SelectboxColumn(options=topics, width="large"),
        })
    st.caption("Click a cell to change it. Add a row at the bottom if an item is missing.")

    a, b = st.columns([1, 4])
    if a.button("💾 Save key", type="primary"):
        items, errors = table_to_items(edited, topics)
        if errors:
            st.error("Please fix:\n" + "\n".join(f"- {e}" for e in errors))
        else:
            key = {"exam_title": title.strip(), "items": items, "pages": draft.get("pages", [])}
            exam.save_key(key)
            S.key_draft = key
            S.key_ver += 1
            msg = f"Answer key saved ({len(items)} items)."
            if exam.students():
                msg += (" Papers checked before keep their old results. If you changed an answer, "
                        "delete those papers on the Check papers page and check them again.")
            flash("success", msg)
            st.rerun()
    if saved and draft == saved and b.button("Next: check papers →"):
        go("Check papers")


def table_to_items(df, topics):
    items, errors, seen = [], [], set()
    for _, row in df.iterrows():
        if not any(cell(row[c]) for c in df.columns):
            continue                                    # empty new row
        try:
            no = int(float(cell(row["Item"])))
        except ValueError:
            errors.append("Every row needs an item number.")
            continue
        if no in seen:
            errors.append(f"Item {no} is listed twice.")
        seen.add(no)
        typ = TYPE_VALUE.get(cell(row["Type"]))
        if not typ:
            errors.append(f"Item {no}: choose a type.")
        answer = cell(row["Answer"])
        if typ == "multiple_choice":
            letter = grading.mc_letter(answer)
            if not letter:
                errors.append(f"Item {no}: a multiple-choice answer must be one letter, a to d.")
            answer = letter or answer
        elif not answer:
            errors.append(f"Item {no}: type the correct answer.")
        topic = cell(row["Topic"])
        if topic not in topics:
            errors.append(f"Item {no}: choose a topic.")
        items.append({
            "item": no, "type": typ, "answer": answer, "answer_text": cell(row["Option text"]),
            "accept": [a.strip() for a in cell(row["Also accept"]).split(",") if a.strip()],
            "topic": topic,
        })
    if not items:
        errors.append("The key has no items.")
    return sorted(items, key=lambda i: i["item"]), errors


# ---------------------------------------------------------------- check papers

def page_check(exam, key):
    st.header("Step 2 · Check papers")
    students = exam.students()

    if S.stu is None:
        no = exam.next_student_no()
        st.subheader(f"Student #{no}")
        capture("stu_pages", exam.scans, f"student_{no:03d}")
        if S.stu_pages and st.button("🤖 Check paper", type="primary", disabled=bool(ollama_problem())):
            check_paper(no, key)
    else:
        show_result(exam, key)

    st.divider()
    show_student_list(exam, students)

    st.divider()
    st.subheader("Done scanning?")
    if S.stu is not None or S.stu_pages:
        st.warning("The paper you are working on is not saved yet.")
    if st.button("📊 Conduct item analysis", type="primary", disabled=not students):
        S.run_analysis = True
        go("Item analysis")


def check_paper(no, key):
    with st.status("Checking the paper...", expanded=True) as status:
        try:
            st.write("The AI is reading the answers (10 seconds to 2 minutes)...")
            with ai_watch():
                read = ai.read_student_paper(S.stu_pages, key, think=S.read_think)
                st.write("Checking the answers against the key...")
                results, _ = grading.grade(key, read["answers"])
        except Exception as e:
            status.update(label="Could not check this paper", state="error")
            st.error(f"The AI could not read the paper: {e}. Try scanning it again.")
            return
        S.stu = {"no": no, "pages": list(S.stu_pages), "name": read["name"], "section": read["section"],
                 "answers": read["answers"], "results": results}
        S.stu_ver += 1
        status.update(label="Done", state="complete")
    st.rerun()


def apply_edits(key, edited):
    """Apply the teacher's table edits. Changed 'Read as' cells are checked again;
    a ticked/unticked 'Correct' box (with the same reading) is the teacher's own mark."""
    stu = S.stu
    rows = {int(r["Item"]): r for _, r in edited.iterrows()}
    changed = []
    for r in stu["results"]:
        row = rows.get(r["item"])
        if row is None:
            continue
        new = cell(row["Read as"])
        if new != r["student_answer"]:
            stu["answers"][r["item"]] = {"answer": new, "unclear": False}
            changed.append(r["item"])
        elif bool(row["Correct"]) != r["correct"]:
            r.update(correct=bool(row["Correct"]), checked_by="teacher",
                     reason="Marked by the teacher", unclear=False)
    if changed:
        part = {"items": [k for k in key["items"] if k["item"] in changed]}
        fresh = {r["item"]: r for r in grading.grade(part, stu["answers"])[0]}
        stu["results"] = [fresh.get(r["item"], r) for r in stu["results"]]
    return changed


def show_result(exam, key):
    stu = S.stu
    results = stu["results"]
    total = len(results)
    score = sum(1 for r in results if r["correct"])
    st.subheader(f"Student #{stu['no']}: score {score} / {total}")

    answered = sum(1 for r in results if r["student_answer"].strip())
    if answered < total // 2:
        st.warning(f"Only {answered} of {total} answers were found. The scan may be crooked, dark or "
                   "upside down. Compare with the image, or discard and scan again.")
    unclear = [str(r["item"]) for r in results if r["unclear"]]
    if unclear:
        st.warning(f"Please look at item(s) {', '.join(unclear)} (highlighted): the AI was not sure.")

    left, right = st.columns([2, 3])
    with left:
        for i, p in enumerate(stu["pages"]):
            st.image(p, caption=f"Page {i + 1}", width="stretch")
    with right:
        a, b = st.columns(2)
        name = a.text_input("Student name", stu["name"], key=f"name_{S.stu_ver}")
        section = b.text_input("Section", stu["section"], key=f"section_{S.stu_ver}")

        key_answers = {k["item"]: key_text(k) for k in key["items"]}
        df = pd.DataFrame([{
            "Item": r["item"], "Key": key_answers.get(r["item"], ""), "Read as": r["student_answer"],
            "Correct": bool(r["correct"]), "Checked by": r["checked_by"], "Reason": r["reason"],
            "Unclear": "⚠️" if r["unclear"] else "",
        } for r in results])
        styled = df.style.apply(lambda row: [UNCLEAR_STYLE if row["Unclear"] else ""] * len(row), axis=1)
        edited = st.data_editor(
            styled, key=f"results_{S.stu_ver}", hide_index=True,
            disabled=["Item", "Key", "Checked by", "Reason", "Unclear"],
            column_config={
                "Item": st.column_config.NumberColumn(width="small"),
                "Read as": st.column_config.TextColumn(
                    help="What the AI read. If it is wrong, type what the student really wrote, "
                         "then click Re-check."),
                "Correct": st.column_config.CheckboxColumn(help="Tick or untick to override the mark."),
                "Reason": st.column_config.TextColumn(width="large"),
                "Unclear": st.column_config.TextColumn(" ", width="small"),
            })
        st.caption("Fix a wrong reading in **Read as** and click **Re-check**. "
                   "To override a mark, tick or untick **Correct**.")

        c1, c2, c3 = st.columns(3)
        if c1.button("🔁 Re-check edited items"):
            stu["name"], stu["section"] = name, section
            with st.spinner("Checking the edited items..."), ai_watch():
                changed = apply_edits(key, edited)
            S.stu_ver += 1
            flash("info", f"Re-checked item(s) {', '.join(map(str, changed))}." if changed
                  else "Marks updated.")
            st.rerun()
        if c2.button("💾 Save & next student", type="primary"):
            if not name.strip():
                st.error("Type the student's name first.")
            else:
                with st.spinner("Saving..."), ai_watch():
                    apply_edits(key, edited)
                    score = sum(1 for r in stu["results"] if r["correct"])
                    exam.save_student(stu["no"], name.strip(), section.strip(), stu["results"], score, stu["pages"])
                flash("success", f"Saved {name.strip()}: {score} / {total}. Put the next paper on the glass.")
                S.stu, S.stu_pages = None, []
                S.stu_ver += 1
                st.rerun()
        if c3.button("🗑️ Discard this paper"):
            S.stu, S.stu_pages = None, []
            st.rerun()


def show_student_list(exam, students):
    st.subheader(f"Checked papers ({len(students)})")
    if not students:
        st.caption("None yet.")
        return
    df = pd.DataFrame([{
        "No.": s["student_no"], "Name": s["name"], "Section": s.get("section", ""),
        "Score": f"{s['score']} / {s['total']}",
        "Teacher/AI-checked items": sum(1 for r in s["results"] if r["checked_by"] != "rule"),
        "Checked at": s.get("checked_at", "").replace("T", " "),
    } for s in students])
    st.dataframe(df, hide_index=True)
    with st.expander("Remove a saved paper"):
        choice = st.selectbox("Paper", students, format_func=lambda s: f"#{s['student_no']} {s['name']}")
        if st.button("Delete this paper"):
            exam.delete_student(choice["student_no"])
            flash("success", f"Deleted #{choice['student_no']} {choice['name']}.")
            st.rerun()


# ---------------------------------------------------------------- item analysis

def page_analysis(exam, key, syllabus):
    st.header("Step 3 · Item analysis")
    students = exam.students()
    if not students:
        st.info("No papers have been checked yet.")
        if st.button("Go to Check papers"):
            go("Check papers")
        return
    st.write(f"**{len(students)}** paper(s) checked.")
    if len(students) < 4:
        st.warning("The discrimination index needs at least 4 papers. With fewer, it is left out.")
    if ollama_problem():
        st.warning("The AI is not available, so the report will have the numbers only.")

    if st.button("📊 Conduct item analysis", type="primary") or S.pop("run_analysis", False):
        with st.status("Running the item analysis...", expanded=True) as status:
            try:
                with ai_watch():
                    _, _, ai_error = run_item_analysis(exam, key, syllabus, progress=st.write)
            except Exception as e:
                status.update(label="Item analysis failed", state="error")
                st.error(f"Item analysis failed: {e}")
                return
            status.update(label="Item analysis done", state="complete", expanded=False)
        if ai_error:
            st.warning(f"The AI write-up failed ({ai_error}). The PDF has the numbers only.")

    saved = exam.load_analysis()
    if saved:
        show_analysis(exam, saved, len(students))


def show_analysis(exam, saved, n_students):
    stats, ai_text = saved["stats"], saved.get("ai") or {}
    if stats["students"] != n_students:
        st.warning(f"This analysis covers {stats['students']} papers, but {n_students} are saved now. "
                   "Click **Conduct item analysis** again to update it.")
    st.caption(f"Made {saved.get('created_at', '').replace('T', ' ')}")

    m = st.columns(5)
    m[0].metric("Students", stats["students"])
    m[1].metric("Mean score", f"{stats['mean_score']} / {stats['total_items']}")
    m[2].metric("MPS", f"{stats['mps']}%")
    m[3].metric("Highest", stats["highest"])
    m[4].metric("Lowest", stats["lowest"])
    if ai_text.get("summary"):
        st.info(ai_text["summary"])

    if os.path.exists(exam.pdf_path):
        with open(exam.pdf_path, "rb") as f:
            st.download_button("⬇️ Download PDF", f.read(), file_name=os.path.basename(exam.pdf_path),
                               mime="application/pdf", type="primary")
        st.caption(f"Also saved at {exam.pdf_path}")

    decisions = {i["item"]: i for i in ai_text.get("items", [])}
    st.subheader("Items")
    st.dataframe(pd.DataFrame([{
        "Item": it["item"], "Topic": it["topic"], "Correct": f"{it['correct']}/{stats['students']}",
        "p": it["difficulty"], "Difficulty": it["difficulty_label"],
        "D": it["discrimination"], "Discrimination": it["discrimination_label"],
        "Decision": decisions.get(it["item"], {}).get("decision", ""),
        "AI remark": decisions.get(it["item"], {}).get("remark", ""),
    } for it in stats["items"]]), hide_index=True,
        column_config={"p": st.column_config.NumberColumn(format="%.2f"),
                       "D": st.column_config.NumberColumn(format="%.2f"),
                       "AI remark": st.column_config.TextColumn(width="large")})

    mc = [it for it in stats["items"] if "choices" in it]
    if mc:
        st.subheader("Distractors (multiple choice)")
        st.dataframe(pd.DataFrame([{
            "Item": it["item"], "Key": it["key"],
            **{l: f"{it['choices'][l]} ✓" if l == it["key"] else str(it["choices"][l]) for l in "abcd"},
            "Blank/other": str(it["choices"]["blank/other"]),
        } for it in mc]), hide_index=True)
        st.caption("How many students chose each option. ✓ = correct answer.")

    remarks = {t["topic"]: t["remark"] for t in ai_text.get("topics", [])}
    st.subheader("Mastery by syllabus topic")
    st.dataframe(pd.DataFrame([{
        "Topic": t["topic"], "Items": ", ".join(map(str, t["items"])), "Mastery": t["mastery_pct"],
        "AI remark": remarks.get(t["topic"], ""),
    } for t in stats["topics"]]), hide_index=True,
        column_config={"Mastery": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
                       "AI remark": st.column_config.TextColumn(width="large")})

    if ai_text.get("recommendations"):
        st.subheader("Recommendations")
        st.markdown("\n".join(f"{i}. {r}" for i, r in enumerate(ai_text["recommendations"], 1)))


# ---------------------------------------------------------------- layout

with st.sidebar:
    st.title("📝 AI Exam Checker")
    st.radio("Go to", PAGES, key="page")
    st.divider()
    st.markdown(f"**Exam:** {S.exam or '(none chosen)'}")
    problem = ollama_problem()
    if problem:
        st.error(problem, icon="🤖")
    else:
        st.success(f"AI ready: {config.MODEL}", icon="🤖")
    found = scanner_name()
    if found:
        st.success(f"Scanner: {found}", icon="🖨️")
    else:
        st.warning(f"No scanner named '{config.SCANNER_NAME}' found. Turn it on, plug in the USB cable "
                   "and click Check again. You can still upload images.", icon="🖨️")
    if st.button("Check again"):
        ollama_problem.clear()
        scanner_name.clear()
        st.rerun()
    st.divider()
    st.toggle("Show AI live output", key="live_view",
              help="Shows what the AI writes while it works, so you can follow it even when it is slow.")
    st.toggle("Let the AI think step by step when reading", key="read_think",
              help="The AI reasons before reading the key or a paper. You can watch its reasoning in the "
                   "live output. Slower; may help with messy handwriting. The item analysis always thinks.")

show_flash()
syllabus = load_syllabus()

if S.page == "Home":
    page_home()
elif not S.exam:
    st.info("Create or open an exam first.")
    if st.button("Go to Home"):
        go("Home")
else:
    exam = Exam(S.exam)
    if S.page == "Answer key":
        page_key(exam, syllabus)
    elif not exam.key:
        st.info("Save the answer key first.")
        if st.button("Go to Answer key"):
            go("Answer key")
    elif S.page == "Check papers":
        page_check(exam, exam.key)
    else:
        page_analysis(exam, exam.key, syllabus)
    if S.live_view:
        show_ai_log()
