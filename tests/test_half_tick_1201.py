# -*- coding: utf-8 -*-
"""A point that earned some of its marks is not ticked as if it earned all of them.

CA faculty round, 25 Nov 2026. Three of the complaints say the same thing about marks
being awarded to work that is wrong:

    "So many items and figures are incorrect in balance sheet on page 5 which are
     not marked as incorrect"                                      (sheet row 2)
    "answers are not matching but still marks are given"           (sheet row 18)
    "ques 1a is not checked properly over marks given"             (sheet row 13)

The cause was one line in teacher_layout.draw_answer:

    kind, value = ("tick", g["awarded"]) if g["awarded"] > 0 else ("cross", None)

Any award at all drew a clean tick. Criterion.met was never consulted, although it is
defined as "awarded == max". MEASURED over 91 CA copies, 2,172 step marks:

    full credit  -> tick    1,062   49%   right
    zero         -> cross     576   27%   right
    PARTIAL      -> tick      534   25%   wrong

Worse, criteria whose points end on the same written row are MERGED and the merged award
is what the verdict tests, so 64 criteria that scored nothing and were marked not met sat
inside a ticked group with no cross anywhere, worth 43.25 marks. Row 2's Q1A.ii is the
shape of it: criterion 0 "States True" earned 1/1, criterion 1 "Reason..." earned 0/1 and
was wrong, the two merged, and the pair was drawn as one tick carrying 1.0.

So the verdict is now three-way, matching the "partial" verdict that _row() already
recorded in the render manifest all along. The merge stays: it exists because two marks
beside one row overlapped and could not be read.
"""
from __future__ import annotations

import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz  # noqa: E402

import pdf_renderer as pr  # noqa: E402
from grader import Criterion, GradeReport, QuestionMark  # noqa: E402
from mathpix import LineBox, PageOCR  # noqa: E402

FAILS = []
W, H = 595.0, 842.0


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def _crit(desc, awarded, maximum, lid):
    return Criterion(description=desc, awarded=awarded, max=maximum,
                     met=(awarded >= maximum - 1e-9), step_line_id=lid,
                     anchor_quote=desc[:12], evidence="" if awarded >= maximum else "see page")


def _build(questions, lines, ca=True):
    doc = fitz.open()
    doc.new_page(width=W, height=H)
    blank = doc.tobytes()
    doc.close()
    report = GradeReport(
        total_score=sum(q.score for q in questions),
        max_total=sum(q.max_score for q in questions),
        overall_remarks="Check your workings before the next test.",
        questions=questions)
    report.evidence_contract = True
    # whole_total is the CA paper flag the renderers already gate CA-only rules on.
    report.whole_total = ca
    pr.build_evaluated_pdf(
        student_pdf_bytes=blank, student_filename="s.pdf", student_pngs=[], report=report,
        ocr_pages=[PageOCR(page=1, image_width=int(W), image_height=int(H), lines=lines)],
        mark_scale=1.0)
    return report


def _verdicts(report, qid):
    return {r.get("kind") for r in (report.render_manifest or [])
            if r.get("qid") == qid and r.get("role") == "step"}


print("== three answers on their own rows: full, partial, nothing ==")
lines, questions = [], []
spec = [("Q1", 2.0, 2.0), ("Q2", 1.0, 2.0), ("Q3", 0.0, 2.0)]
for i, (qid, got, mx) in enumerate(spec):
    y = 80.0 + i * 180.0
    lid = f"P1L{i}"
    lines.append(LineBox(line_id=lid, text=f"{qid} working {i}", bbox=(70.0, y, 320.0, y + 16.0), page=1))
    questions.append(QuestionMark(
        qid=qid, score=got, max_score=mx, page=1, y_fraction=y / H,
        remark="" if got >= mx else "Figure is wrong", objective=False, mark_style="per_step",
        anchor_line_id=lid, criteria=[_crit(f"{qid} step", got, mx, lid)]))
rep = _build(questions, lines)

check("full marks draw a tick", _verdicts(rep, "Q1") == {"tick"}, f"{_verdicts(rep,'Q1')}")
check("PART marks draw a half tick, not a tick", _verdicts(rep, "Q2") == {"half"},
      f"{_verdicts(rep,'Q2')}")
check("no marks draw a cross", _verdicts(rep, "Q3") == {"cross"}, f"{_verdicts(rep,'Q3')}")

print("== the manifest still calls partial credit 'partial' ==")
partial = [r for r in rep.render_manifest if r.get("qid") == "Q2" and r.get("role") == "step"]
check("verdict is 'partial'", partial and partial[0].get("verdict") == "partial",
      f"{[r.get('verdict') for r in partial]}")
check("and the score beside it is the part earned", partial and abs(float(partial[0]["score"]) - 1.0) < 1e-6,
      f"{[r.get('score') for r in partial]}")
full = [r for r in rep.render_manifest if r.get("qid") == "Q1" and r.get("role") == "step"]
check("full credit is still 'correct'", full and full[0].get("verdict") == "correct",
      f"{[r.get('verdict') for r in full]}")

print("== row 2's Q1A.ii: a right half and a wrong half merged onto one row ==")
# Both criteria end on the same written line, so the layout merges them. The merged
# award is 1.0 of 2.0 and must NOT read as a correct answer.
lid = "P1L0"
merged_line = [LineBox(line_id=lid, text="True. Closing stock adjusted against purchases",
                       bbox=(70.0, 90.0, 430.0, 108.0), page=1)]
q = QuestionMark(qid="Q1A.ii", score=1.0, max_score=2.0, page=1, y_fraction=0.11,
                 remark="No reason for matching statements", objective=False,
                 mark_style="per_step", anchor_line_id=lid,
                 criteria=[_crit("States True", 1.0, 1.0, lid),
                           _crit("Reason: causes unknown", 0.0, 1.0, lid)])
rep2 = _build([q], merged_line)
kinds = _verdicts(rep2, "Q1A.ii")
check("the merged pair is NOT a plain tick", "tick" not in kinds, f"{kinds}")
check("it reads as part marks or carries a cross",
      bool(kinds & {"half", "cross"}), f"{kinds}")

print("== OTHER categories are untouched: one tick for any positive award ==")
# pdf_renderer says so where the CA rule lives: "Other categories keep one tick for any
# positive award, as their reviewers asked." Commerce and school copies must not change.
lines_o, questions_o = [], []
for i, (qid, got, mx) in enumerate(spec):
    y = 80.0 + i * 180.0
    lid = f"P1L{i}"
    lines_o.append(LineBox(line_id=lid, text=f"{qid} working {i}", bbox=(70.0, y, 320.0, y + 16.0), page=1))
    questions_o.append(QuestionMark(
        qid=qid, score=got, max_score=mx, page=1, y_fraction=y / H,
        remark="" if got >= mx else "Figure is wrong", objective=False, mark_style="per_step",
        anchor_line_id=lid, criteria=[_crit(f"{qid} step", got, mx, lid)]))
rep_other = _build(questions_o, lines_o, ca=False)
check("a non-CA partial mark keeps the plain tick",
      "half" not in _verdicts(rep_other, "Q2"), f"{_verdicts(rep_other,'Q2')}")
check("and a non-CA zero still crosses",
      _verdicts(rep_other, "Q3") == {"cross"} or not _verdicts(rep_other, "Q3"),
      f"{_verdicts(rep_other,'Q3')}")

print("== an objective item keeps its plain tick ==")
olid = "P1L0"
oline = [LineBox(line_id=olid, text="Q.1 -> C", bbox=(70.0, 90.0, 300.0, 106.0), page=1)]
oq = QuestionMark(qid="Q1", score=1.0, max_score=1.0, page=1, y_fraction=0.11, remark="",
                  objective=True, mark_style="single", anchor_line_id=olid,
                  correct_option="C", chosen_option="C", is_correct=True)
rep3 = _build([oq], oline)
answer_kinds = {r.get("kind") for r in rep3.render_manifest
                if r.get("qid") == "Q1" and r.get("role") == "answer"}
check("a correct MCQ is a tick", answer_kinds in ({"tick"}, set()), f"{answer_kinds}")

print("== the half tick draws, and draws more ink than a plain tick ==")


def _ink(fn):
    doc = fitz.open()
    page = doc.new_page(width=200, height=200)
    fn(page, 60.0, 120.0, size=26, seed="s1")
    n = len(page.get_drawings())
    doc.close()
    return n


plain, half = _ink(pr._draw_tick), _ink(pr._draw_half_tick)
check("the half tick puts a bar through the tick", half > plain, f"tick={plain} half={half}")

if FAILS:
    print(f"FAILED: {len(FAILS)} -> {FAILS}")
    sys.exit(1)
print("ALL CHECKS PASSED")
