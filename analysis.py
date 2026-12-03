"""Item analysis numbers. Counting is done here in code; the AI interprets the numbers."""


def difficulty_label(p):
    if p > 0.75:
        return "Easy"
    if p >= 0.25:
        return "Average"
    return "Difficult"


def discrimination_label(d):
    if d is None:
        return "n/a"
    if d >= 0.40:
        return "Very good"
    if d >= 0.30:
        return "Good"
    if d >= 0.20:
        return "Fair"
    if d >= 0:
        return "Poor"
    return "Negative"


def compute(key, students):
    """students: list of saved student records (each has 'results' and 'score')."""
    n = len(students)
    total_items = len(key["items"])
    scores = [s["score"] for s in students]

    # Upper and lower 27% groups (needs at least 4 students).
    ranked = sorted(students, key=lambda s: s["score"], reverse=True)
    group = max(1, round(n * 0.27)) if n >= 4 else 0
    upper = ranked[:group]
    lower = ranked[-group:] if group else []

    def got_right(student, item_no):
        return any(r["item"] == item_no and r["correct"] for r in student["results"])

    items = []
    for k in key["items"]:
        no = k["item"]
        correct = sum(1 for s in students if got_right(s, no))
        p = correct / n if n else 0
        if group:
            u = sum(1 for s in upper if got_right(s, no))
            l = sum(1 for s in lower if got_right(s, no))
            d = (u - l) / group
        else:
            u = l = None
            d = None
        row = {
            "item": no, "type": k["type"], "topic": k["topic"],
            "correct": correct, "difficulty": round(p, 2), "difficulty_label": difficulty_label(p),
            "upper_correct": u, "lower_correct": l,
            "discrimination": None if d is None else round(d, 2),
            "discrimination_label": discrimination_label(d),
        }
        if k["type"] == "multiple_choice":
            counts = {"a": 0, "b": 0, "c": 0, "d": 0, "blank/other": 0}
            for s in students:
                ans = next((r["student_answer"] for r in s["results"] if r["item"] == no), "")
                letter = (ans or "").strip().lower()[:1]
                counts[letter if letter in "abcd" and letter else "blank/other"] += 1
            row["key"] = k["answer"]
            row["choices"] = counts
        items.append(row)

    topics = {}
    for row in items:
        t = topics.setdefault(row["topic"], {"topic": row["topic"], "items": [], "correct": 0})
        t["items"].append(row["item"])
        t["correct"] += row["correct"]
    for t in topics.values():
        possible = len(t["items"]) * n
        t["mastery_pct"] = round(100 * t["correct"] / possible, 1) if possible else 0
        del t["correct"]

    mean = sum(scores) / n if n else 0
    return {
        "students": n,
        "total_items": total_items,
        "mean_score": round(mean, 2),
        "mps": round(100 * mean / total_items, 1) if total_items else 0,
        "highest": max(scores) if scores else 0,
        "lowest": min(scores) if scores else 0,
        "group_size": group,
        "items": items,
        "topics": sorted(topics.values(), key=lambda t: t["mastery_pct"]),
    }
