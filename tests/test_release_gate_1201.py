# -*- coding: utf-8 -*-
"""The internal release gate must not cry wolf, and must ask what faculty ask.

tools/check_released_copies.py is the in-house check that is supposed to catch what a
faculty reviewer would send back, BEFORE the batch goes out. Run against 17 real CA
copies on 1 Dec 2026 it reported 91 problems, and three of its loudest findings were
its own bugs:

  * "every scored question is named on the copy" failed 17 of 17. It compared the
    internal qid "Q1.a" against PDF text that prints "Q1(a)" (wording.question_label).
    Every CA paper with lettered sub-parts failed, always, for nothing.
  * "question scores add up to the total" failed 10 of 17. It compared the parts sum
    against `score`, the value ROUNDED to the whole mark a student is shown, instead of
    `score_exact`. F07's parts summed to 18.5 and were shown as 19; F15's 17.25 as 17.
  * "released, not held" failed 17 of 17 because categories/ca.py sets
    auto_release=False for CA on purpose. A policy, not a fault on the sheet.

Together those put the measured pass rate at 0% and buried the rows that can actually
be worked on. A gate that fails whatever it is shown teaches the team to ignore it,
which is worse than having no gate, and two months of defect-chasing ran alongside it.

After the fixes the same 17 copies report 64 problems and the worst rows are real ones:
step marks 35%, objective verdicts out of order 38%, cover order 76%.

This pins all three, plus the two checks added for complaints the gate had no question
for: missing step marks (CA rows 17 and 20) and overlapping margin comments (22 of the
50 complaints in the 25 Nov round).
"""
from __future__ import annotations

import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import tempfile  # noqa: E402

import fitz  # noqa: E402

from check_released_copies import POLICY_CHECKS, check_copy  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def _case(tmp, *, questions, score, score_exact=None, report=None, text="Q1(a) Q1(b)"):
    """A case folder the way a run leaves one: status.json, report.json, the PDF."""
    os.makedirs(tmp, exist_ok=True)
    result = {"release": True, "warning": "", "score": score, "max": 10.0,
              "questions": questions}
    if score_exact is not None:
        result["score_exact"] = score_exact
    json.dump({"state": "released", "results": [result]},
              open(os.path.join(tmp, "status.json"), "w", encoding="utf-8"))
    if report is not None:
        json.dump(report, open(os.path.join(tmp, "report.json"), "w", encoding="utf-8"))
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), text, fontsize=11)
    doc.save(os.path.join(tmp, "evaluated.pdf"))
    doc.close()


def _named(results, name):
    return next((ok for n, ok, _ in results if n == name), None)


root = tempfile.mkdtemp(prefix="gate1201-")

print("== a lettered sub-part printed as Q1(a) counts as named ==")
# status.json calls them Q1.a and Q1.b; the copy prints Q1(a) and Q1(b), as it should.
qs = [{"q": "Q1.a", "score": 2.0, "max": 2.0, "remark": ""},
      {"q": "Q1.b", "score": 2.0, "max": 2.0, "remark": ""}]
d1 = os.path.join(root, "letters")
_case(d1, questions=qs, score=4.0, score_exact=4.0, text="Q1(a) ... Q1(b) ...")
res = check_copy("letters", d1, None)
check("the check passes on the printed label", _named(res, "every scored question is named on the copy") is True)

print("== and a question genuinely absent from the copy is still caught ==")
d2 = os.path.join(root, "absent")
_case(d2, questions=qs, score=4.0, score_exact=4.0, text="Q1(a) only")
res2 = check_copy("absent", d2, None)
check("a missing question still fails", _named(res2, "every scored question is named on the copy") is False)

print("== the parts sum is judged against score_exact, not the rounded score ==")
# F07 for real: parts 18.5, shown to the student as 19.
qs3 = [{"q": "Q1", "score": 9.0, "max": 10.0, "remark": "x"},
       {"q": "Q2", "score": 9.5, "max": 10.0, "remark": "y"}]
d3 = os.path.join(root, "rounded")
_case(d3, questions=qs3, score=19.0, score_exact=18.5, text="Q1 Q2")
res3 = check_copy("rounded", d3, None)
check("deliberate display rounding is not a defect",
      _named(res3, "question scores add up to the total") is True)

print("== a real arithmetic error is still caught ==")
d4 = os.path.join(root, "wrong")
_case(d4, questions=qs3, score=25.0, score_exact=25.0, text="Q1 Q2")
res4 = check_copy("wrong", d4, None)
check("parts that do not match score_exact fail",
      _named(res4, "question scores add up to the total") is False)

print("== the CA hold is policy, and named as such ==")
check("'released, not held' is a policy row", "released, not held" in POLICY_CHECKS)
check("'no warning on the result' is a policy row", "no warning on the result" in POLICY_CHECKS)
check("a real quality check is NOT excused as policy",
      "no two margin comments are written over each other" not in POLICY_CHECKS)

print("== the two checks added for the 25 Nov complaints ==")
# "In descriptive part step marks are not mentioned in all questions." (rows 17, 20)
rep_missing = {"questions": [
    {"qid": "Q2", "max_score": 5.0, "objective": False, "criteria": []},
    {"qid": "Q3", "max_score": 4.0, "objective": False,
     "criteria": [{"description": "a", "max": 4.0, "awarded": 4.0}]},
]}
d5 = os.path.join(root, "nosteps")
_case(d5, questions=[{"q": "Q2", "score": 5.0, "max": 5.0, "remark": ""},
                     {"q": "Q3", "score": 4.0, "max": 4.0, "remark": ""}],
      score=9.0, score_exact=9.0, report=rep_missing, text="Q2 Q3")
res5 = check_copy("nosteps", d5, None)
check("a multi-mark answer with no criteria is caught",
      _named(res5, "every multi-mark descriptive answer shows its step marks") is False)

rep_ok = {"questions": [{"qid": "Q3", "max_score": 4.0, "objective": False,
                         "criteria": [{"description": "a", "max": 4.0, "awarded": 4.0}]}],
          "step_detail_missing": []}
d6 = os.path.join(root, "steps")
_case(d6, questions=[{"q": "Q3", "score": 4.0, "max": 4.0, "remark": ""}],
      score=4.0, score_exact=4.0, report=rep_ok, text="Q3")
res6 = check_copy("steps", d6, None)
check("a fully step-marked copy passes",
      _named(res6, "every multi-mark descriptive answer shows its step marks") is True)

# "there is overlapping of comments" (22 of the 50 complaints)
rep_overlap = {"questions": [], "render_manifest": [
    {"qid": "Q1", "role": "feedback", "page": 1, "bbox": [500, 100, 580, 140]},
    {"qid": "Q2", "role": "feedback", "page": 1, "bbox": [500, 105, 580, 145]},
    {"qid": "Q3", "role": "feedback", "page": 1, "bbox": [500, 400, 580, 440]},
]}
d7 = os.path.join(root, "overlap")
_case(d7, questions=[{"q": "Q1", "score": 1.0, "max": 1.0, "remark": ""}],
      score=1.0, score_exact=1.0, report=rep_overlap, text="Q1")
res7 = check_copy("overlap", d7, None)
check("two comments written over each other are caught",
      _named(res7, "no two margin comments are written over each other") is False)

rep_clear = {"questions": [], "render_manifest": [
    {"qid": "Q1", "role": "feedback", "page": 1, "bbox": [500, 100, 580, 140]},
    {"qid": "Q2", "role": "feedback", "page": 1, "bbox": [500, 300, 580, 340]},
    {"qid": "Q3", "role": "feedback", "page": 2, "bbox": [500, 100, 580, 140]},
]}
d8 = os.path.join(root, "clear")
_case(d8, questions=[{"q": "Q1", "score": 1.0, "max": 1.0, "remark": ""}],
      score=1.0, score_exact=1.0, report=rep_clear, text="Q1")
res8 = check_copy("clear", d8, None)
check("comments that clear each other pass",
      _named(res8, "no two margin comments are written over each other") is True)
check("and the same y on a DIFFERENT page is not an overlap",
      _named(res8, "no two margin comments are written over each other") is True)

print("== a copy with no report.json is skipped, not failed ==")
d9 = os.path.join(root, "noreport")
_case(d9, questions=[{"q": "Q1", "score": 1.0, "max": 1.0, "remark": ""}],
      score=1.0, score_exact=1.0, report=None, text="Q1")
res9 = check_copy("noreport", d9, None)
check("the step-marks check is absent rather than failing",
      _named(res9, "every multi-mark descriptive answer shows its step marks") is None)
check("the overlap check is absent rather than failing",
      _named(res9, "no two margin comments are written over each other") is None)

if FAILS:
    print(f"FAILED: {len(FAILS)} -> {FAILS}")
    sys.exit(1)
print("ALL CHECKS PASSED")
