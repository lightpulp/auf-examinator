"""Everything that talks to Ollama: reading scans, checking answers, item analysis."""
import contextlib
import json
import os
import re
import tempfile
import threading

import ollama
from PIL import Image

import config

client = ollama.Client(host=config.OLLAMA_HOST)


# ---------------------------------------------------------------- helpers

def check_ollama():
    """Return None if Ollama and the model are ready, else an error message."""
    try:
        models = client.list()
    except Exception as e:
        return f"Cannot reach Ollama at {config.OLLAMA_HOST} ({e}). Is the Ollama app running?"
    names = [m.model for m in models.models]
    base = config.MODEL if ":" in config.MODEL else config.MODEL + ":latest"
    if base not in names:
        return f"Model '{config.MODEL}' is not downloaded. Run:  ollama pull {config.MODEL}"
    return None


def _prepare_image(path):
    """Shrink a scan so the model reads it faster. Returns a temp file path."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((config.MAX_IMAGE_SIDE, config.MAX_IMAGE_SIDE))
        fd, out = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        im.save(out, "JPEG", quality=90)
    return out


# ---------------------------------------------------------------- live output
# The UI can watch what the model writes while it works (see ui.py, "Show AI live output").
# While `with live_output(handler):` is active in a thread, handler(event, text) is called with
# event "start" (text = what the AI is about to do), "thinking" (its reasoning) or "content" (its answer).

_live = threading.local()


@contextlib.contextmanager
def live_output(handler):
    old = getattr(_live, "handler", None)
    _live.handler = handler
    try:
        yield
    finally:
        _live.handler = old


def _emit(event, text):
    handler = getattr(_live, "handler", None)
    if handler:
        handler(event, text)


def _stream(**kwargs):
    """Run one chat request, passing each piece of text to the live handler. Returns the full answer."""
    parts = []
    for chunk in client.chat(stream=True, **kwargs):
        msg = chunk["message"]
        if msg.get("thinking"):
            _emit("thinking", msg["thinking"])
        if msg.get("content"):
            parts.append(msg["content"])
            _emit("content", msg["content"])
    return "".join(parts)


def _chat(prompt, images=None, schema=None, think=False, label="Working"):
    message = {"role": "user", "content": prompt}
    temp_files = []
    if images:
        temp_files = [_prepare_image(p) for p in images]
        message["images"] = temp_files
    kwargs = dict(
        model=config.MODEL,
        messages=[message],
        options={"temperature": 0, "num_ctx": 16384},
        keep_alive="30m",
    )
    if schema:
        kwargs["format"] = schema
    _emit("start", label)
    try:
        try:
            text = _stream(think=think, **kwargs)
        except (TypeError, ollama.ResponseError):
            # Older ollama library, or a model build without a thinking switch.
            _emit("start", label + " (retrying without thinking)")
            text = _stream(**kwargs)
    finally:
        for f in temp_files:
            try:
                os.remove(f)
            except OSError:
                pass
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if not schema:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if match:
            return json.loads(match.group(0))
        raise


def _think(think):
    return config.READ_THINK if think is None else think


def _topic_names(syllabus):
    return [t for unit in syllabus["units"] for t in unit["topics"]]


# ---------------------------------------------------------------- 1. answer key

KEY_SCHEMA = {
    "type": "object",
    "properties": {
        "exam_title": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "integer"},
                    "type": {"type": "string", "enum": ["multiple_choice", "identification"]},
                    "answer": {"type": "string"},
                    "answer_text": {"type": "string"},
                    "accept": {"type": "array", "items": {"type": "string"}},
                    "topic": {"type": "string"},
                },
                "required": ["item", "type", "answer", "answer_text", "accept", "topic"],
            },
        },
    },
    "required": ["exam_title", "items"],
}


def read_answer_key(image_paths, syllabus, think=None):
    topics = _topic_names(syllabus)
    prompt = f"""You are reading a scanned ANSWER KEY for a {syllabus['course']} exam.

Extract EVERY item number and its correct answer.
- Multiple-choice items: put ONLY the lowercase letter in "answer" (for example "b"),
  and the option text in "answer_text" (for example "50 miles per hour").
- Identification items: put the correct term in "answer", leave "answer_text" empty,
  and put any alternatives the key lists (such as "Also accept") in "accept".
- Ignore a dash or "—" in the accept column; that means no alternatives.

Then decide which ONE syllabus topic each item tests. Use a topic name copied exactly
from this list:
{json.dumps(topics, indent=2)}

Return the exam title if you can see one."""
    data = _chat(prompt, image_paths, KEY_SCHEMA, _think(think), "Reading the answer key")
    for it in data["items"]:
        if it["type"] == "multiple_choice":
            it["answer"] = it["answer"].strip().lower()[:1]
        if it["topic"] not in topics:
            it["topic"] = _closest_topic(it["topic"], topics)
    data["items"].sort(key=lambda x: x["item"])
    return data


def _closest_topic(text, topics):
    from rapidfuzz import process
    match = process.extractOne(text or "", topics)
    return match[0] if match else topics[0]


# ---------------------------------------------------------------- 2. student paper

STUDENT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "section": {"type": "string"},
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "integer"},
                    "answer": {"type": "string"},
                    "unclear": {"type": "boolean"},
                },
                "required": ["item", "answer", "unclear"],
            },
        },
    },
    "required": ["name", "section", "answers"],
}


def read_student_paper(image_paths, key, think=None):
    item_lines = "\n".join(
        f"- Item {it['item']}: {'multiple choice (a-d)' if it['type'] == 'multiple_choice' else 'identification (written words)'}"
        for it in key["items"]
    )
    prompt = f"""You are reading a student's answered exam paper (scanned). It may include handwriting.

The exam has these items:
{item_lines}

For EACH item, report the student's FINAL answer exactly as they gave it:
- Multiple choice: return only the letter (a, b, c or d) the student chose. It may be circled,
  checked, underlined, shaded or written on a blank. If one choice is crossed out, use the other.
- Identification: copy the words the student wrote, keeping their spelling mistakes. Do NOT fix them.
- If the item is blank, return "".
- Set "unclear" to true if the handwriting or marking is hard to read.
- Do NOT solve the problems yourself. Report only what the student wrote.

Also read the student's name and section from the top of the paper ("" if not written)."""
    data = _chat(prompt, image_paths, STUDENT_SCHEMA, _think(think), "Reading the student's answers")
    answers = {a["item"]: {"answer": a["answer"].strip(), "unclear": a["unclear"]} for a in data["answers"]}
    return {"name": data["name"].strip(), "section": data["section"].strip(), "answers": answers}


# ---------------------------------------------------------------- 3. checking

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "integer"},
                    "correct": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["item", "correct", "reason"],
            },
        }
    },
    "required": ["results"],
}


def judge_answers(cases):
    """cases: list of dicts with item, type, key_answer, accept, student_answer."""
    prompt = f"""You are a Grade 7 math teacher checking a student's answers against the answer key.

For each item decide if the student's answer should be marked CORRECT.
- Mark correct if it means the same as the key answer or an accepted alternative,
  even with small spelling mistakes or different wording.
- Mark wrong if it names a different concept (for example "ratio" is NOT "rate",
  "proportional" is NOT "proportion"), is incomplete, or has the wrong value.
- Multiple choice: correct only if the letter or the option text matches the key.
Give a short reason (under 15 words) for each item.

Items to check:
{json.dumps(cases, indent=2)}"""
    data = _chat(prompt, schema=JUDGE_SCHEMA, label=f"Checking {len(cases)} answer(s) the rules could not decide")
    return {r["item"]: r for r in data["results"]}


# ---------------------------------------------------------------- 4. item analysis

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "integer"},
                    "remark": {"type": "string"},
                    "decision": {"type": "string", "enum": ["Retain", "Revise", "Discard"]},
                },
                "required": ["item", "remark", "decision"],
            },
        },
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "remark": {"type": "string"},
                },
                "required": ["topic", "remark"],
            },
        },
        "recommendations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "items", "topics", "recommendations"],
}


def write_item_analysis(stats, syllabus, key):
    item_info = [
        {"item": it["item"], "type": it["type"], "topic": it["topic"],
         "correct_answer": it["answer"] + (f") {it['answer_text']}" if it.get("answer_text") else "")}
        for it in key["items"]
    ]
    prompt = f"""You are a school assessment specialist writing an item analysis for a teacher.

Syllabus:
{json.dumps(syllabus, indent=2)}

Exam items:
{json.dumps(item_info, indent=2)}

Results (already computed, do NOT recalculate):
{json.dumps(stats, indent=2)}

How to read the numbers:
- difficulty (p) = share of students who got the item right. Below 0.25 is difficult, above 0.75 is easy.
- discrimination (D) = upper group minus lower group, divided by group size.
  0.40+ very good, 0.30-0.39 good, 0.20-0.29 fair (consider revising), below 0.20 poor (revise or discard).
  A negative D means weaker students did better than stronger ones; check the item or the key.
- distractors = how many students picked each wrong option. A wrong option nobody picks is not working.
  A wrong option picked more than the right one points to a misconception or a key error.

Write:
1. "summary": 2-4 sentences on how the class did overall, using the MPS.
2. "items": for EVERY item, one or two sentences explaining what the numbers say and the likely
   student misconception, plus a decision: Retain, Revise or Discard.
3. "topics": for each syllabus topic tested, one sentence on mastery.
4. "recommendations": 3-5 concrete teaching actions, naming the topics to reteach first.
Keep the language simple and practical for a teacher."""
    return _chat(prompt, schema=ANALYSIS_SCHEMA, think=config.ANALYSIS_THINK, label="Writing the item analysis")
