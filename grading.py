"""Checks a student's answers against the key.

Clear cases (a matching letter, an exact or near-exact term) are checked by rules.
Everything else goes to the AI, which decides and gives a reason.
"""
import re

from rapidfuzz import fuzz

import ai
import config


def normalize(text):
    text = (text or "").lower().strip()
    text = re.sub(r"[^\w\s%$.]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .")


def mc_letter(text):
    """'b', 'B', '(b)', 'b.', 'b) 50 mph' -> 'b'. Anything else -> None."""
    t = (text or "").strip().lower()
    m = re.match(r"^\(?\s*([a-d])\s*[\).:]?\s*$", t) or re.match(r"^\(?\s*([a-d])\s*[\).:]\s+\S", t)
    return m.group(1) if m else None


def _rule_check(key_item, student_answer):
    """Return (correct, reason) or None if the rules can't decide."""
    if not student_answer.strip():
        return False, "No answer"

    if key_item["type"] == "multiple_choice":
        letter = mc_letter(student_answer)
        if letter is None:
            return None
        if letter == key_item["answer"]:
            return True, f"Chose {letter}, matches key"
        return False, f"Chose {letter}, key is {key_item['answer']}"

    student = normalize(student_answer)
    targets = [normalize(key_item["answer"])] + [normalize(a) for a in key_item.get("accept", [])]
    targets = [t for t in targets if t]
    if student in targets:
        return True, "Matches key"
    for t in targets:
        if abs(len(student) - len(t)) <= 1 and fuzz.ratio(student, t) >= config.FUZZY_THRESHOLD:
            return True, f"Minor spelling slip of '{t}'"
    return None


def grade(key, answers):
    """answers: {item_number: {"answer": str, "unclear": bool}}. Returns (results, score)."""
    results = []
    for_ai = []
    for k in key["items"]:
        entry = answers.get(k["item"], {"answer": "", "unclear": True})
        student_answer = entry["answer"]
        row = {
            "item": k["item"], "type": k["type"], "topic": k["topic"],
            "student_answer": student_answer, "unclear": entry.get("unclear", False),
            "correct": False, "reason": "", "checked_by": "rule",
        }
        decided = _rule_check(k, student_answer)
        if config.AI_CHECK_ALL and student_answer.strip():
            decided = None
        if decided is None:
            row["checked_by"] = "AI"
            for_ai.append({
                "item": k["item"], "type": k["type"],
                "key_answer": k["answer"] + (f") {k['answer_text']}" if k.get("answer_text") else ""),
                "accept": k.get("accept", []),
                "student_answer": student_answer,
            })
        else:
            row["correct"], row["reason"] = decided
        results.append(row)

    if for_ai:
        try:
            verdicts = ai.judge_answers(for_ai)
        except Exception as e:
            print(f"  [AI] Checking failed: {e}")
            verdicts = {}
        for row in results:
            if row["checked_by"] == "AI":
                v = verdicts.get(row["item"])
                if v:
                    row["correct"], row["reason"] = bool(v["correct"]), v["reason"]
                else:
                    row["correct"], row["reason"] = False, "AI could not check; please review"
                    row["unclear"] = True

    score = sum(1 for r in results if r["correct"])
    return results, score
