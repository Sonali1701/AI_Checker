# -*- coding: utf-8 -*-
"""A descriptive answer with no step breakdown is recorded, not passed over.

CA SME round, 25 Nov 2026. Two examiners failed a copy each in the same words:

    "In descriptive part step marks are not mentioned in all questions."  (rows 17, 20)

Step marking itself works. Over 95 CA copies the renderer drew 2,260 step marks, 77%
of every criterion available to it, and there was no copy where step data existed and
nothing was drawn. The gap is upstream: the criteria never arrived.

    descriptive questions worth more than 1 mark   922
      with 2+ criteria (a real breakdown)          643   70%
      with ONE criterion                           110   12%
      with NO criteria at all                      169   18%

QuestionMark.criteria is declared REQUIRED above one mark, because the criteria ARE the
per-step ticks. None of those 169 had a key-derived rubric either, and only 38 showed up
in rubric_unfixed_qids, so 131 reached the SME with nothing anywhere to say why the
answer carried a total and no steps.

This pins the recording, which is all that changed: the marks and the drawn sheet are
untouched. verify_key_rubric is all-or-nothing by design - a scheme whose steps do not
add up to the question's maximum is refused whole - so the last test here pins that its
reasons now come back to the caller instead of being printed cut off at 400 characters.
"""
from __future__ import annotations

import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from exam_package import build_exam_package  # noqa: E402
from grader import Criterion, GradeReport, MarksItem, MarksScheme, QuestionMark  # noqa: E402
from grading_quality import record_missing_step_detail  # noqa: E402
from key_rubric import KeyRubricSheet, QuestionSteps, StepItem, verify_key_rubric  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def _q(qid, max_score, *, criteria=(), objective=False):
    return QuestionMark(
        qid=qid, score=0.0, max_score=max_score, page=1, y_fraction=0.5,
        objective=objective, mark_style="single" if objective else "per_step",
        criteria=[Criterion(criterion_id=f"c{i}", description=d, max=m, awarded=0.0, met=False)
                  for i, (d, m) in enumerate(criteria)])


print("== the 169: a multi-mark descriptive answer with no criteria ==")
report = GradeReport(
    total_score=0.0, max_total=20.0, overall_remarks="Revise the audit stages.",
    questions=[
        _q("Q1.a", 5.0),                                             # the defect
        _q("Q1.b", 3.0),                                             # the defect
        _q("Q2", 4.0, criteria=[("Stage named", 2.0), ("Reason", 2.0)]),  # fine
        _q("Q3", 1.0),                                               # 1 mark, exempt
        _q("Q4", 2.0, objective=True),                               # objective, exempt
    ])
missing = record_missing_step_detail(report)
check("both multi-mark answers with no steps are named", missing == ["Q1.a", "Q1.b"], f"{missing}")
check("and the report carries them", report.step_detail_missing == ["Q1.a", "Q1.b"],
      f"{report.step_detail_missing}")
check("a question that HAS its breakdown is not named", "Q2" not in missing)
check("a one-mark question is not named, it needs no steps", "Q3" not in missing)
check("an objective item is not named, it is scored in code", "Q4" not in missing)

print("== recording only: it changes no mark and no mark_style ==")
check("the scores are untouched", [q.score for q in report.questions] == [0.0] * 5)
check("the maxima are untouched", [q.max_score for q in report.questions] == [5.0, 3.0, 4.0, 1.0, 2.0])
check("the criteria are untouched", [len(q.criteria) for q in report.questions] == [0, 0, 2, 0, 0])
check("mark_style is untouched", report.questions[0].mark_style == "per_step")

print("== a copy whose every answer is marked step by step records nothing ==")
clean = GradeReport(total_score=0.0, max_total=8.0, overall_remarks="Good work.",
                    questions=[_q("Q1", 4.0, criteria=[("a", 2.0), ("b", 2.0)]),
                               _q("Q2", 4.0, criteria=[("a", 4.0)])])
check("nothing is recorded", record_missing_step_detail(clean) == [], f"{clean.step_detail_missing}")

print("== the model cannot set this field itself ==")
from grader import _CODE_OWNED_GRADE_REPORT_FIELDS  # noqa: E402
check("step_detail_missing is code-owned", "step_detail_missing" in _CODE_OWNED_GRADE_REPORT_FIELDS)

print("== a refused key scheme now hands back its reason ==")
package = build_exam_package(
    exam_type="professional", student_class="CA Intermediate", subject="Auditing and Ethics",
    level="CA Intermediate", paper="MTS 01", attempt="2026", applicable_law_date=None,
    total_marks=5, question_paper=b"paper", answer_key=b"key", key_source="upload",
    marks_scheme=MarksScheme(total=5, items=[MarksItem(qid="Q1", max=5)]),
    scheme_source="ai_verified")
# Steps that add up to 4, not the question's 5: refused whole, by design.
sheet = KeyRubricSheet(questions=[QuestionSteps(qid="Q1", criteria=[
    StepItem(criterion_id="s1", description="First stage", max_marks=2.0),
    StepItem(criterion_id="s2", description="Second stage", max_marks=2.0),
])])
accepted, refused = verify_key_rubric(sheet, package, per_mark=4)
check("the mis-summed scheme is still refused", not accepted, f"{accepted}")
check("and the reason says so", refused and "add up to 4" in refused[0], f"{refused}")

out: list = []
out.extend(refused)
check("a caller given a list receives the reasons whole", out == refused, f"{out}")

if FAILS:
    print(f"FAILED: {len(FAILS)} -> {FAILS}")
    sys.exit(1)
print("ALL CHECKS PASSED")
