# -*- coding: utf-8 -*-
"""Check released copies the way a faculty reviewer would open them.

Run after a live batch to answer one question per copy: is there anything here a
reviewer would send back? Every check is a fault actually found on a real copy at
some point, so a clean table means the batch is worth their time.

    python tools/check_released_copies.py --dir faculty_review_20260905
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz  # noqa: E402

from remark_quality import fragment_problem, remark_quality_problem  # noqa: E402
from wording import question_label  # noqa: E402

# Checks that record a POLICY decision rather than a fault on the sheet. A CA copy is
# held because categories/ca.py sets auto_release=False, which is deliberate and true of
# every CA copy, so scoring it as a defect drowns the rows that can be acted on.
POLICY_CHECKS = frozenset({"released, not held", "no warning on the result"})

STRIP_MIN_WIDTH = 175.0
STRIP_FRACTION = 0.24


def content_width(page_width: float) -> float:
    """The student's own writing area, before the marks strip was added."""
    # strip = max(0.24 * original, 175), so the original inverts by which arm won.
    wide = page_width / (1.0 + STRIP_FRACTION)
    return wide if wide >= STRIP_MIN_WIDTH / STRIP_FRACTION else page_width - STRIP_MIN_WIDTH


def is_red(color) -> bool:
    return bool(color) and color[0] > 0.6 and color[1] < 0.4 and color[2] < 0.4


def _mark_count(strokes: list[tuple[int, "fitz.Rect"]]) -> int:
    """How many distinct marks those strokes draw.

    A tick is ~16 tapered sub-segments and a circled number is a circle plus its
    digits, so strokes have to be grouped before they can be counted. 8pt is well
    above the ~1.5pt spacing along one stroke and well below the gap between two
    marks on neighbouring lines of ordinary handwriting.
    """
    groups: list[tuple[int, "fitz.Rect"]] = []
    for page, rect in strokes:
        hit = None
        for gi, (gp, gr) in enumerate(groups):
            if gp == page and (gr + (-8, -8, 8, 8)).intersects(rect):
                hit = gi
                break
        if hit is None:
            groups.append((page, +rect))
        else:
            groups[hit] = (page, groups[hit][1] | rect)
    merged = True
    while merged:
        merged = False
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                if (groups[a][0] == groups[b][0]
                        and (groups[a][1] + (-8, -8, 8, 8)).intersects(groups[b][1])):
                    groups[a] = (groups[a][0], groups[a][1] | groups[b][1])
                    del groups[b]
                    merged = True
                    break
            if merged:
                break
    return len(groups)


def check_copy(slug: str, case_dir: str, official_total: float | None) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []

    def add(name, ok, detail=""):
        out.append((name, bool(ok), str(detail)))

    status_path = os.path.join(case_dir, "status.json")
    if not os.path.isfile(status_path):
        add("the copy was graded at all", False, "no status.json")
        return out
    status = json.load(open(status_path, encoding="utf-8"))
    results = status.get("results") or []
    if not results:
        add("the copy was released", False, f"state={status.get('state')!r}")
        return out
    r = results[0]

    add("released, not held", r.get("release") is True,
        f"held_reasons={r.get('held_reasons')} error={r.get('error')}")
    add("no warning on the result", not (r.get("warning") or "").strip(),
        (r.get("warning") or "")[:200])

    score, max_score = r.get("score"), r.get("max")
    if official_total is not None:
        add("marked out of the paper's official total",
            max_score is not None and abs(float(max_score) - official_total) < 0.01,
            f"{max_score} vs official {official_total}")
    add("score is within the denominator",
        score is not None and max_score is not None and 0 <= float(score) <= float(max_score) + 1e-6,
        f"{score}/{max_score}")

    questions = r.get("questions") or []
    add("every question carries a score", all("score" in q for q in questions), len(questions))
    part_sum = sum(float(q.get("score") or 0) for q in questions)
    # Against score_exact, not score. `score` is the display value, rounded to the whole
    # mark the student is shown; `score_exact` is the sum the questions actually carry.
    # Comparing with `score` failed 10 of 17 copies in ca_b162 for half and quarter-mark
    # rounding that is deliberate: F07 parts 18.5 shown as 19, F15 parts 17.25 shown as
    # 17. score_exact matched the parts sum on every one of the 17.
    exact = r.get("score_exact")
    against = float(exact) if exact is not None else (float(score) if score is not None else None)
    add("question scores add up to the total",
        against is not None and abs(part_sum - against) < 0.05,
        f"parts {part_sum:g} vs {'score_exact' if exact is not None else 'total'} {against}")

    # Feedback a student would actually read.
    bad_quality = [f"{q.get('q')}: {remark_quality_problem(q.get('remark'))}"
                   for q in questions
                   if float(q.get("score") or 0) < float(q.get("max") or 0) - 1e-9
                   and remark_quality_problem(q.get("remark"))]
    add("no unusable deduction remark", not bad_quality, "; ".join(bad_quality[:4]))
    fragments = [f"{q.get('q')}: {q.get('remark')!r}" for q in questions
                 if fragment_problem(q.get("remark"))]
    add("no remark is a fragment naming nothing", not fragments, "; ".join(fragments[:3]))

    # The two things the 25 Nov CA faculty round failed copies for that nothing here
    # was asking about. Both need report.json (status.json's question rows carry only
    # q/score/max/remark), so both are skipped rather than guessed at when it is absent.
    report = None
    report_path = os.path.join(case_dir, "report.json")
    if os.path.isfile(report_path):
        try:
            report = json.load(open(report_path, encoding="utf-8"))
        except (OSError, ValueError):
            report = None
    if report is not None:
        report_questions = report.get("questions") or []
        # "In descriptive part step marks are not mentioned in all questions."
        # (two examiners, same sentence, CA rows 17 and 20). criteria ARE the per-step
        # ticks, so a multi-mark descriptive answer without them shows a total only.
        no_steps = report.get("step_detail_missing")
        if no_steps is None:
            no_steps = [str(q.get("qid") or "") for q in report_questions
                        if not q.get("objective")
                        and float(q.get("max_score") or 0) > 1
                        and not (q.get("criteria") or [])]
        add("every multi-mark descriptive answer shows its step marks", not no_steps,
            f"{len(no_steps)} without steps: " + ", ".join(list(no_steps)[:8]))

        # "there is overlapping of comments" / "some of the comments are not
        # understandable as there is overlap" (Bihar and UP English, 22 of 50
        # complaints). Same 15%-of-the-smaller-area rule grading_quality gates on.
        notes = [row for row in (report.get("render_manifest") or [])
                 if row.get("role") == "feedback" and row.get("bbox")]
        clashes = []
        for i, first in enumerate(notes):
            box_a = fitz.Rect(first["bbox"])
            for second in notes[i + 1:]:
                if second.get("page") != first.get("page"):
                    continue
                box_b = fitz.Rect(second["bbox"])
                hit = box_a & box_b
                if (not hit.is_empty
                        and hit.get_area() > 0.15 * min(box_a.get_area(), box_b.get_area())):
                    clashes.append(f"{first.get('qid')}/{second.get('qid')}")
        add("no two margin comments are written over each other", not clashes,
            f"{len(clashes)} overlapping pair(s): " + ", ".join(clashes[:6]))

    pdfs = [f for f in os.listdir(case_dir) if f.lower().endswith(".pdf")]
    if not pdfs:
        add("an evaluated PDF was produced", False, "no pdf in the case folder")
        return out
    doc = fitz.open(os.path.join(case_dir, pdfs[0]))
    add("an evaluated PDF was produced", doc.page_count > 0, f"{pdfs[0]} ({doc.page_count} pages)")

    text = "".join(p.get_text() for p in doc)
    exotic = sorted({c for c in text if ord(c) > 255})
    add("every character on the copy is drawable", not exotic, "".join(exotic)[:40])

    qids = [str(q.get("q") or "") for q in questions]
    # Compare against the label the PDF actually PRINTS, not the internal id. The copy
    # renders "Q1.a" as "Q1(a)" (wording.question_label), so a straight substring test
    # reported every CA paper with lettered sub-parts as missing all of its questions:
    # 17 of 17 copies in ca_b162, every one of them a false alarm. A check that fails
    # whatever it is shown teaches the team to ignore it, which is worse than no check.
    missing = [q for q in qids
               if q and q not in text and question_label(q) not in text]
    add("every scored question is named on the copy", not missing, ", ".join(missing[:8]))

    # Marks on the student's own answer, not only stacked in the margin.
    on_answer = in_strip = 0
    strokes: list[tuple[int, "fitz.Rect"]] = []
    for i in range(doc.page_count):
        page = doc[i]
        edge = content_width(page.rect.width)
        for dr in page.get_drawings():
            if not is_red(dr.get("color") or dr.get("fill")):
                continue
            rect = dr["rect"]
            if rect.width > page.rect.width * 0.5 or rect.height > page.rect.height * 0.5:
                continue  # the strip's own border rule, not a mark
            if rect.x1 <= edge + 2:
                on_answer += 1
                strokes.append((i, +rect))
            elif rect.x0 >= edge - 2:
                in_strip += 1
    add("marks are drawn on the student's answer", on_answer > 0,
        f"on-answer {on_answer}, strip {in_strip}")

    # ...and on EVERY answer, not just somewhere on the copy. "on_answer > 0" passed
    # on a copy where a part-marked question carried nothing at all: not ticked (it
    # is not right), not crossed (it is not wrong), its total printed 200pt away in
    # the margin. One question in three can go unmarked and this check still saw a
    # well-marked copy, because it was counting strokes for the whole PDF.
    marks = _mark_count(strokes)
    blank_words = ("unattempt", "not attempt", "not graded", "no answer",
                   "left blank", "blank answer")
    attempted = [q for q in questions
                 if not any(w in (q.get("remark") or "").lower() for w in blank_words)]
    add("there is a mark on the sheet for every answer the student wrote",
        marks >= len(attempted),
        f"{marks} mark(s) drawn for {len(attempted)} attempted question(s)"
        f" ({len(questions) - len(attempted)} unattempted)")


    # WHAT A READER SEES, not just what the numbers add up to. Both of the faults a
    # reviewer caught by eye - a cover listing "Q1, Q1b, Q1a, Q1c" and a strip reading
    # "Q8, Q6, Q4, Q2" - passed every check above, because none of them looked at the
    # ORDER of anything or at whether two different questions can be told apart.
    def qid_key(qid):
        import re as _re
        m = _re.match(r"\s*[Qq]?\s*(\d+)", qid or "")
        suffix = "".join(c for c in (qid or "") if c.isalpha()).lower().lstrip("q")
        return (int(m.group(1)) if m else 9999, suffix)

    cover = doc[0].get_text()
    # ONLY the question-wise totals column. "Where marks were lost" repeats the same
    # qids with reasons after them, and matching those too made the order check fail
    # on a cover that was in fact correctly ordered.
    listed = re.findall(r"^(Q[\w.]+):\s*[\d.]+\s*/", cover, re.MULTILINE)
    add("the cover lists questions in paper order",
        listed == sorted(listed, key=qid_key)
        or _sections_then_order(listed, qid_key),
        " ".join(listed[:14]))

    # A paper that numbers two parts from 1 (CA: Part I MCQ Q1-Q8, Part II Q1(a)-Q4(b))
    # must say which is which, or "Q1: 2/2" reads as a part of "Q1a: 1/5".
    bare = {q for q in listed if q[1:].isdigit()}
    subbed = {q for q in listed if not q[1:].isdigit()}
    collide = {q for q in subbed
               if any(b for b in bare if qid_key(b)[0] == qid_key(q)[0])}
    add("sections are named when two parts share a number",
        not collide or ("Objective" in cover and "Descriptive" in cover),
        f"{sorted(collide)[:6]} share a number with an MCQ but the cover names no section")

    # Strip verdicts, page by page, must read down in question order.
    for i in range(doc.page_count):
        page = doc[i]
        edge = content_width(page.rect.width)
        rows = []
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for sp in l["spans"]:
                    t = sp["text"].strip()
                    if sp["bbox"][0] >= edge - 2 and re.match(r"^Q[\w.]+\s", t + " "):
                        rows.append((round(sp["bbox"][1]), t.split()[0]))
        # Objective verdicts only. A descriptive entry sits beside its own answer, and
        # a student who writes 1(b) before 1(a) SHOULD get a strip that reads Q1b then
        # Q1a - it is following their sheet, which is the point. Checking those for
        # question order reported a correct copy as broken.
        order = [q for _y, q in sorted(rows) if q[1:].isdigit()]
        if len(order) > 1:
            add(f"page {i + 1} objective verdicts read in question order",
                order == sorted(order, key=qid_key), " ".join(order[:12]))
    # ...and the whole objective block belongs on one page, next to the answers.
    obj_pages = {}
    for i in range(doc.page_count):
        page = doc[i]
        edge = content_width(page.rect.width)
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for sp in l["spans"]:
                    t = sp["text"].strip()
                    if sp["bbox"][0] >= edge - 2 and re.match(r"^Q\d+\s", t + " "):
                        obj_pages.setdefault(i + 1, []).append(t.split()[0])
    strays = [p for p, qs in obj_pages.items() if len(qs) == 1] if len(obj_pages) > 1 else []
    add("objective verdicts are not scattered one per page", not strays,
        f"single verdict stranded on page(s) {strays}")
    doc.close()
    return out


def _sections_then_order(listed, qid_key) -> bool:
    """True when the list is ordered within each part, MCQs first then sub-parts."""
    bare = [q for q in listed if q[1:].isdigit()]
    subbed = [q for q in listed if not q[1:].isdigit()]
    return (listed == bare + subbed
            and bare == sorted(bare, key=qid_key)
            and subbed == sorted(subbed, key=qid_key))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--totals", default="",
                    help="slug=total,slug=total — the paper's official marks")
    ap.add_argument("--summary-only", action="store_true",
                    help="print the per-requirement scorecard alone, not every copy")
    args = ap.parse_args()

    totals = {}
    for pair in args.totals.split(","):
        if "=" in pair:
            k, v = pair.split("=", 1)
            totals[k.strip()] = float(v)

    slugs = sorted(d for d in os.listdir(args.dir)
                   if os.path.isdir(os.path.join(args.dir, d)))
    failures = 0
    # name -> [copies that reached this check, copies that passed it], insertion-ordered
    per_requirement: "dict[str, list[int]]" = {}
    clean_copies = 0
    for slug in slugs:
        if not args.summary_only:
            print("=" * 78)
            print(slug)
        copy_ok = True
        for raw_name, ok, detail in check_copy(slug, os.path.join(args.dir, slug),
                                               totals.get(slug)):
            # "page 3 objective verdicts read in question order" is one requirement
            # checked per page, not a new requirement per page. Left apart, a copy with
            # seven pages added seven scorecard rows of one sample each.
            name = re.sub(r"^page \d+ ", "page ", raw_name)
            if not args.summary_only:
                print(f"  [{'PASS' if ok else 'FAIL'}] {raw_name}"
                      + (f" — {detail}" if detail and not ok else
                         (f"  ({detail})" if detail and "on-answer" in detail else "")))
            tally = per_requirement.setdefault(name, [0, 0])
            tally[0] += 1
            tally[1] += 1 if ok else 0
            failures += 0 if ok else 1
            copy_ok = copy_ok and ok
        clean_copies += 1 if copy_ok else 0

    # The scorecard. A copy only passes faculty review when EVERY requirement holds at
    # once, so the batch's pass rate is roughly the product of the rates below, not the
    # average of them. That is why per-copy totals alone never showed where to spend
    # effort: 9 requirements at 85% each multiply out to about 23%, which is what the
    # CA round measured (7 good-to-go of 29). Fix the worst row first - it is the only
    # move that shifts the product appreciably.
    print("=" * 78)
    print("PER-REQUIREMENT SCORECARD (worst first)")
    print("-" * 78)
    product = 1.0
    policy_rows = []
    for name, (seen, passed) in sorted(per_requirement.items(),
                                       key=lambda kv: kv[1][1] / max(1, kv[1][0])):
        rate = passed / max(1, seen)
        if name in POLICY_CHECKS:
            policy_rows.append((name, rate, passed, seen))
            continue
        product *= rate
        bar = "#" * int(round(rate * 20))
        print(f"  {rate:>5.0%} {bar:<20} {name}  ({passed}/{seen})")
    if policy_rows:
        # A CA copy is held because categories/ca.py says CA output is a first draft,
        # not because anything on the sheet is wrong. Counting that as a defect put the
        # product at 0% and hid every row that can actually be worked on.
        print("-" * 78)
        print("  not quality, policy (auto_release=False for this category):")
        for name, rate, passed, seen in policy_rows:
            print(f"  {rate:>5.0%} {'':<20} {name}  ({passed}/{seen})")
    print("-" * 78)
    quality_count = len(per_requirement) - len(policy_rows)
    print(f"  {quality_count} quality requirements measured over {len(slugs)} copies")
    if slugs:
        print(f"  copies meeting every quality requirement : {clean_copies}/{len(slugs)} "
              f"({clean_copies / len(slugs):.0%})")
        print(f"  product of the quality rates above       : {product:.0%}   "
              "<- what the pass rate tends to, if they fail independently")
    print("=" * 78)
    print(f"{len(slugs)} copies checked, {failures} problem(s)")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
