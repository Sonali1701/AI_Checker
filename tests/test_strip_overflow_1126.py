# -*- coding: utf-8 -*-
"""A crowded margin drops a note rather than writing it through its neighbour.

Bihar and UP English, SME round of 25 Nov 2026: 22 of 23 copies were failed, and
the reason given over and over was the same one.

    "Objective answers marking is not understandable; there is overlapping of
     comments, and in subjective answers, no comments are given."   (row 177)
    "Some of the comments are not understandable as there is overlap."  (row 181)

Across that batch the rendered-copy check counted 5,900 pairs of margin notes
written over each other. Row 181 is the shape of it: forty-odd one-mark objective
answers down a single page, each asking the margin for a score line plus a reason
like "Correct answer is (C) He has gone to Delhi." A page's strip is one column the
height of the page, so the demand simply exceeds it.

The placement code knew this and overlapped on purpose - _reserve_strip_slot's last
resort returned the preferred y with no free slot, and the comment said the
feedback-overlap preflight would catch it. That held while a flagged copy stayed
in-house. Build 136 made every reviewed copy upload anyway, so the overlap became
the thing the SME opened.

So the ladder degrades instead: the whole note, then the score on its own, then
nothing. Nothing is lost by dropping the reason, because the cover's "Where marks
were lost" carries every reason in full and grows to fit them - that is what the
last test here pins, since the whole fix rests on it.
"""
from __future__ import annotations

import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz  # noqa: E402

from grader import GradeReport, QuestionMark  # noqa: E402
from mathpix import LineBox, PageOCR  # noqa: E402
from pdf_renderer import build_evaluated_pdf  # noqa: E402
from pdf_renderer import _report_strip_lost, _strip_lost_text  # noqa: E402

FAILS = []
W, H = 595.0, 842.0


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


REASON = "Correct answer is (C) He has gone to Delhi."


def _page_bytes():
    doc = fitz.open()
    doc.new_page(width=W, height=H)
    return doc.tobytes()


def _build(n_questions: int):
    """n objective answers stacked down one page, every one of them wrong."""
    lines, questions = [], []
    for i in range(n_questions):
        y = 60.0 + i * ((H - 120.0) / max(1, n_questions))
        lid = f"P1L{i}"
        lines.append(LineBox(line_id=lid, text=f"Q.{i + 1} -> A",
                             bbox=(80.0, y, 300.0, y + 14.0), page=1))
        questions.append(QuestionMark(
            qid=f"Q{i + 1}", score=0.0, max_score=1.0, page=1,
            y_fraction=y / H, remark=REASON, objective=True,
            correct_option="C", chosen_option="A", anchor_line_id=lid))
    report = GradeReport(total_score=0.0, max_total=float(n_questions),
                         overall_remarks="Revise tenses before the next test.",
                         questions=questions)
    report.evidence_contract = True
    pdf = build_evaluated_pdf(
        student_pdf_bytes=_page_bytes(), student_filename="s.pdf", student_pngs=[],
        report=report,
        ocr_pages=[PageOCR(page=1, image_width=int(W), image_height=int(H), lines=lines)],
        mark_scale=1.0)
    return report, pdf


def _overlaps(report):
    """The pairs grading_quality.check_render_manifest would call unreadable."""
    notes = [r for r in getattr(report, "render_manifest", [])
             if r.get("role") == "feedback" and r.get("bbox")]
    bad = []
    for i, first in enumerate(notes):
        a = fitz.Rect(first["bbox"])
        for second in notes[i + 1:]:
            if second.get("page") != first.get("page"):
                continue
            b = fitz.Rect(second["bbox"])
            hit = a & b
            if not hit.is_empty and hit.get_area() > 0.15 * min(a.get_area(), b.get_area()):
                bad.append((first["qid"], second["qid"]))
    return bad, notes


print("== a margin with room still prints the reason, unchanged ==")
_rep, _ = _build(6)
_bad, _notes = _overlaps(_rep)
check("six notes all get drawn", len(_notes) == 6, f"{len(_notes)} drawn")
check("and none of them overlap", not _bad, f"{_bad}")

print("== the crowded page that failed the SME round ==")
_rep45, _ = _build(45)
_bad45, _notes45 = _overlaps(_rep45)
check("NO two margin notes are written over each other", not _bad45,
      f"{len(_bad45)} overlapping pair(s), e.g. {_bad45[:4]}")
check("the strip still carries as many notes as fit", len(_notes45) > 0,
      f"{len(_notes45)} drawn")
check("a crowded page is reported, not silently thinned",
      len(_notes45) == 45 or getattr(_rep45, "strip_overflow", None),
      f"{len(_notes45)} of 45 drawn, strip_overflow="
      f"{getattr(_rep45, 'strip_overflow', None)}")

print("== every reason survives, because the cover carries them all ==")
_lost = _report_strip_lost(_rep45)
check("the cover lists a reason for all 45 lost marks", len(_lost) == 45, f"{len(_lost)}")
check("and each one carries the real text",
      all(REASON in _strip_lost_text(q, _rep45) for q in _lost))
_drawn_qids = {n["qid"] for n in _notes45}
_cover_qids = {q.qid for q in _lost}
check("no question is missing from both the margin and the cover",
      not ({f"Q{i + 1}" for i in range(45)} - (_drawn_qids | _cover_qids)),
      f"{sorted({f'Q{i + 1}' for i in range(45)} - (_drawn_qids | _cover_qids))}")

print("== the overlap never comes back as the page gets fuller ==")
for _n in (20, 30, 60):
    _r, _ = _build(_n)
    _b, _ = _overlaps(_r)
    check(f"{_n} answers on one page: no overlap", not _b, f"{len(_b)} pair(s)")

if FAILS:
    print(f"FAILED: {len(FAILS)} -> {FAILS}")
    sys.exit(1)
print("ALL CHECKS PASSED")
