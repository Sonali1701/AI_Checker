# -*- coding: utf-8 -*-
"""Two refusals the 28 Nov 2026 run needed and did not have (operator, 30 Nov 2026).

1. A printed or typed document is refused BEFORE the first paid call. The check that
   already did this (paper_match.not_answer_sheet_reason) reads the OCR text, so a
   document that kills the reader never reaches it: 22 students uploaded the same
   15-page CBSE Science sample question paper, Mathpix answered "Internal error" on
   its page 6 every time, and all 22 were skipped with nothing posted to them.

2. A block heading's marks tag is not a question. Section A's "Multiple Choice
   Questions: [5 Marks]" was counted as a 5-mark question, so the operator's correct
   15-mark scheme for ICSE Physics Subjective Test 05 was refused as contradicting
   the paper and 20 real copies were skipped on every run.

Offline fixtures: the PDFs are built here, nothing is read from a run folder.
"""
from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace as NS

import fitz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import grader  # noqa: E402
from typed_sheets import printed_document_reason  # noqa: E402


def printed_pdf(pages: int = 15, lines: int = 26) -> bytes:
    """A printed document: real text in the page's own text layer, no photo."""
    with fitz.open() as doc:
        for number in range(pages):
            page = doc.new_page()
            for row in range(lines):
                page.insert_text((50, 60 + row * 26),
                                 f"{number + 1}.{row + 1} The question paper prints this line "
                                 "of type for every candidate to read.", fontsize=11)
        return doc.tobytes()


def photographed_pdf(pages: int = 6, ocr_layer: bool = False) -> bytes:
    """A photographed answer sheet: a picture covering each page, and (optionally) a
    scanner app's invisible OCR layer over it, which is not print."""
    with fitz.open() as doc:
        for _ in range(pages):
            page = doc.new_page()
            photo = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 900, 1200))
            photo.set_rect(photo.irect, (245, 243, 236))
            page.insert_image(page.rect, pixmap=photo)
            if ocr_layer:
                for row in range(24):
                    page.insert_text((50, 60 + row * 28),
                                     "Ans 3 the force on the body is measured in newton and "
                                     "the work done is a scalar quantity",
                                     fontsize=11, render_mode=3)   # invisible
        return doc.tobytes()


def scheme(*pairs) -> NS:
    items = []
    for qid, maximum in pairs:
        items.append(NS(qid=qid, max=float(maximum)))
    return NS(items=items)


# The paper text as its own text layer reads it, section headings and all.
PHYSICS_PAPER = """Foundation
Subjective Test- 05 (Infinity Pro)
Q1
SECTION-A
Multiple Choice Questions: [5 Marks]
A uniform metre rule weighs 2 N and is pivoted at its 40 cm mark.
[1 M]
Q2
A body moves at constant speed along a horizontal circular path.
[1 M]
Q3
A ray enters glass from air at 30 degrees to the normal.
[1 M]
Q4
A thin concave lens in air has focal length -25 cm. Its power is:
[1 M]
Q5
Red and violet rays enter an ordinary glass prism from air.
[1 M]
Q6
Answer the following parts. [2 + 1 + 1 = 4 Marks]
(a) An object is 24 cm in front of a thin convex lens.
[2]
Q7
SECTION-B
Attempt any three questions. Each question carries 2 marks. [2 x 3 = 6 marks]
A 0.40 kg ball is released from rest 10 m above the ground.
[2]
"""

PHYSICS_SCHEME = scheme(("Q1", 1), ("Q2", 1), ("Q3", 1), ("Q4", 1), ("Q5", 1),
                        ("Q6.a", 2), ("Q6.b", 1), ("Q6.c", 1),
                        ("Q7", 2), ("Q8", 2), ("Q9", 2), ("Q10", 2))


class PrintedDocumentBeforeOcrTests(unittest.TestCase):
    def test_a_printed_question_paper_is_refused_with_no_page_sent_to_mathpix(self):
        reason = printed_document_reason(printed_pdf(), "upload.pdf")
        self.assertIn("typed or printed document", reason)
        self.assertIn("handwritten answer sheet", reason)
        # Student-facing wording: plain sentences, no semicolons and no dashes.
        self.assertNotIn(";", reason)
        self.assertNotIn(" - ", reason)
        self.assertNotIn("—", reason)

    def test_the_wording_is_the_one_the_check_after_ocr_already_gives(self):
        """A student reads one sentence whichever check caught the upload."""
        import inspect  # noqa: PLC0415
        import paper_match  # noqa: PLC0415
        sentence = printed_document_reason(printed_pdf(pages=2), "upload.pdf")
        self.assertIn(sentence.split(". ")[0], inspect.getsource(paper_match))

    def test_a_photographed_answer_sheet_is_never_called_printed(self):
        self.assertEqual(printed_document_reason(photographed_pdf(), "copy.pdf"), "")

    def test_a_scanner_apps_invisible_ocr_layer_is_not_print(self):
        """Adobe Scan and Lens write the text they read over the photo, invisibly. A
        genuine handwritten sheet scanned that way must still be graded."""
        self.assertEqual(printed_document_reason(photographed_pdf(ocr_layer=True), "copy.pdf"), "")

    def test_a_worksheet_of_printed_questions_and_written_answers_still_goes_on(self):
        """Half printed is not more than half: the check after OCR decides it."""
        with fitz.open(stream=printed_pdf(pages=4), filetype="pdf") as printed:
            with fitz.open(stream=photographed_pdf(pages=4), filetype="pdf") as shot:
                printed.insert_pdf(shot)
                mixed = printed.tobytes()
        self.assertEqual(printed_document_reason(mixed, "worksheet.pdf"), "")

    def test_what_cannot_be_judged_from_the_file_is_left_to_the_reader(self):
        self.assertEqual(printed_document_reason(b"", "copy.pdf"), "")
        self.assertEqual(printed_document_reason(b"not a pdf at all", "copy.pdf"), "")
        self.assertEqual(printed_document_reason(printed_pdf(pages=2), "photo.jpg"), "")

    def test_the_gate_runs_before_the_reader_and_exempts_a_typed_category(self):
        import inspect  # noqa: PLC0415
        import pipeline  # noqa: PLC0415
        body = inspect.getsource(pipeline.grade_sheet)
        gate = body.index("printed_document_reason(")
        self.assertIn("not intake.typed_submissions", body[:gate])
        # The reader is reached through grade_prepared, after the gate.
        self.assertLess(gate, body.index("grade_prepared("))


class BeforeStraighteningTests(unittest.TestCase):
    """grade_copy straightens the copy before grade_sheet sees it, and straightening
    can rasterise the upload. MEASURED 2026-11-30: a 20-page school register of 41,161
    characters came out of normalize_orientation as 20 page images with no text layer,
    so the test inside grade_sheet saw pictures, let it through, and the copy died in
    Mathpix with a proxy 500. The test therefore runs on the copy as downloaded, which
    is also ahead of the orientation probe, itself a paid call for a scanned upload.
    """

    def batch(self):
        return {"cfg": NS(category="school", exam_type="school"), "qp_pngs": [],
                "ak_pngs": None, "ak_text": None, "marks_scheme": None}

    def test_a_printed_document_is_refused_before_the_copy_is_straightened(self):
        import grading_engine  # noqa: PLC0415
        from strict_grading import StrictGradeError  # noqa: PLC0415

        def orienter(cfg, usage):
            def orient(data, name):
                raise AssertionError("the copy was straightened before it was refused")
            return orient

        def grade(**kwargs):
            raise AssertionError("grade_sheet was reached")

        with self.assertRaises(StrictGradeError) as refused:
            grading_engine.grade_copy(self.batch(), "register.pdf", printed_pdf(pages=4),
                                      orienter=orienter, grade=grade)
        self.assertEqual(refused.exception.code, "NOT_AN_ANSWER_SHEET")

    def test_a_photographed_sheet_still_reaches_the_straightening(self):
        import grading_engine  # noqa: PLC0415

        class Reached(Exception):
            pass

        def orienter(cfg, usage):
            def orient(data, name):
                raise Reached()
            return orient

        with self.assertRaises(Reached):
            grading_engine.grade_copy(self.batch(), "copy.pdf", photographed_pdf(),
                                      orienter=orienter, grade=lambda **kw: None)

    def test_a_typed_category_is_exempt_here_too(self):
        import grading_engine  # noqa: PLC0415

        class Reached(Exception):
            pass

        def orienter(cfg, usage):
            def orient(data, name):
                raise Reached()
            return orient

        batch = self.batch()
        batch["cfg"] = NS(category="innovation", exam_type="school")
        with self.assertRaises(Reached):
            grading_engine.grade_copy(batch, "assignment.pdf", printed_pdf(pages=4),
                                      orienter=orienter, grade=lambda **kw: None)


class BlockHeadingTagTests(unittest.TestCase):
    def test_a_section_heading_total_is_not_counted_as_a_question(self):
        counts = dict(grader.printed_tag_counts(PHYSICS_PAPER))
        self.assertEqual(counts, {1.0: 5})

    def test_the_operators_correct_scheme_is_no_longer_refused(self):
        self.assertEqual(grader.scheme_tag_shortfall(PHYSICS_SCHEME, PHYSICS_PAPER, 15.0), {})
        self.assertEqual(grader.scheme_contradicts_paper(PHYSICS_SCHEME, PHYSICS_PAPER, 15.0), "")

    def test_a_scheme_that_really_disagrees_is_still_refused(self):
        """The guard exists for the CA Final Auditing run that scored a 29-mark copy
        at 85. Dropping block totals must not blunt it."""
        bogus = scheme(("Q1", 3), ("Q2", 3.5), ("Q3", 6.5))
        self.assertIn("does not have",
                      grader.scheme_contradicts_paper(bogus, PHYSICS_PAPER, 15.0))

    def test_a_real_five_mark_question_under_a_section_heading_keeps_its_tag(self):
        """Only a tag that is EXACTLY the tags beneath it is a block total, so a real
        5-mark question headed by a section is still a question."""
        paper = ("Section A\n"
                 "Q1 Describe the experiment in full. [5 Marks]\n"
                 "Q2 State the law. [1 Mark]\n"
                 "Q3 Define power. [1 Mark]\n"
                 "Q4 Define work. [1 Mark]\n")
        self.assertEqual(dict(grader.printed_tag_counts(paper)), {5.0: 1, 1.0: 3})
        self.assertIn("worth 5", grader.scheme_contradicts_paper(
            scheme(("Q1", 1), ("Q2", 1), ("Q3", 1), ("Q4", 1)), paper, 8.0))

    def test_a_paper_with_no_headings_reads_exactly_as_before(self):
        paper = ("Q1 Define work. [1 Mark]\nQ2 State the law. [1 Mark]\n"
                 "Q3 Derive the formula. [5 Marks]\n")
        self.assertEqual(dict(grader.printed_tag_counts(paper)), {1.0: 2, 5.0: 1})


if __name__ == "__main__":
    unittest.main()
