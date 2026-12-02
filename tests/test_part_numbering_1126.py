# -*- coding: utf-8 -*-
"""A part that restarts its numbering keeps the paper's own numbers.

CA SME round, 25 Nov 2026. Five of the nineteen failed copies were failed for the
same thing, in three different examiners' words:

    "also question numbering is on continuous basis."            (row 16, Auditing)
    "Question numbering is on continuoua basis which is not correct"   (row 19)
    "The subjective questions were numbered incorrectly."        (rows 23, 24, Corp Law)
    "subjective question numbering is mismatched with the answer key"  (rows 30-32)

CA Inter Auditing and Ethics, Master Test 01, Jan 2027 Group-02 says so itself:

    (2) Part-A comprises 15 Multiple Choice Questions (MCQs).
    (3) Part-B comprises 6 questions having 3 parts each ...
    (3) The answer to each descriptive question of all parts [Q1 (a), (b), (c)] ...

Part-B is Q1 to Q6. The marks scheme came back Q16.a .. Q21.c - the reader had
carried on counting from the fifteen MCQs - so no mark on the copy could be matched
to a question on the paper and the SME could not check the marking at all.

The id carries the part letter instead, 'QB2.a' and not 'Q17.a'. Nothing downstream
had to change for that; this pins the contract the schema description now relies on,
so a later edit cannot quietly take it away:

  * 'QB2.a' reads as 'Q2(a)', which is what the paper prints and the student wrote;
  * Part A's 'Q1' and Part B's 'QB1' stay DIFFERENT ids, so one cannot take the
    other's marks;
  * the section reader still recognises the part.
"""
from __future__ import annotations

import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from types import SimpleNamespace  # noqa: E402

from exam_package import normalize_qid  # noqa: E402
from grader import MarksItem  # noqa: E402
from wording import question_label, question_labels  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


print("== a part-lettered id reads as the paper prints it ==")
for qid, want in (("QB1.a", "Q1(a)"), ("QB2.b", "Q2(b)"), ("QB6.c", "Q6(c)"),
                  ("QB3", "Q3"), ("Q1", "Q1")):
    got = question_label(qid)
    check(f"{qid} reads as {want}", got == want, f"got {got!r}")

print("== Part A's Q1 and Part B's Q1 are not the same question ==")
check("their ids stay distinct", normalize_qid("Q1") != normalize_qid("QB1"),
      f"{normalize_qid('Q1')!r} == {normalize_qid('QB1')!r}")
check("and a part's sub-parts stay distinct from each other",
      len({normalize_qid(q) for q in ("QB1.a", "QB1.b", "QB1.c")}) == 3)
check("a Part B part is not confused with a Part A one",
      normalize_qid("QA2.a") != normalize_qid("QB2.a"))

print("== the whole Auditing paper labels the way the SMEs asked for ==")
# Part-A: 15 MCQs. Part-B: 6 questions of 3 parts each. 21 questions, 50 marks.
mcqs = [MarksItem(qid=f"Q{n}", max=1.0) for n in range(1, 16)]
descriptive = [MarksItem(qid=f"QB{n}.{p}", max=35.0 / 18)
               for n in range(1, 7) for p in ("a", "b", "c")]
report = SimpleNamespace(
    questions=[SimpleNamespace(qid=i.qid, objective=i.qid.startswith("Q") and "." not in i.qid)
               for i in mcqs + descriptive],
    section_totals=[])
labels = question_labels(report)
check("every one of the 21 questions is represented", len(labels) == 15 + 18, f"{len(labels)}")
check("the descriptive part runs Q1 to Q6, not Q16 to Q21",
      {labels[f"QB{n}.a"] for n in range(1, 7)} == {f"Q{n}(a)" for n in range(1, 7)},
      f"{sorted({labels[f'QB{n}.a'] for n in range(1, 7)})}")
check("no descriptive question is labelled Q16 or above",
      not [v for k, v in labels.items() if k.startswith("QB")
           and any(v.startswith(f"Q{n}") for n in range(16, 22))],
      f"{[v for k, v in labels.items() if k.startswith('QB')]}")
check("no two questions share a label",
      len(set(labels.values())) == len(labels),
      f"{len(set(labels.values()))} labels for {len(labels)} questions")

print("== the schema still tells the reader to do this ==")
desc = MarksItem.model_fields["qid"].description or ""
check("the description forbids numbering across a part boundary",
      "across a part boundary" in desc.lower() or "never number straight on" in desc.lower(),
      desc[:90])
check("and gives the QB2.a form", "QB2.a" in desc, desc[:90])

if FAILS:
    print(f"FAILED: {len(FAILS)} -> {FAILS}")
    sys.exit(1)
print("ALL CHECKS PASSED")
