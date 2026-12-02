# -*- coding: utf-8 -*-
"""The three causes behind the 9 copies still skipped on 30 Nov 2026 (operator, 1 Dec 2026).

1. An upload that did not arrive whole was skipped after three full attempts. Proven at
   source that day with HEAD on the portal's own files: Content-Length equalled the bytes
   we had stored (24,576 / 204,800 / 13,960,416), so the download was doing its job and
   the file is short on the portal. MuPDF opens such a file by rebuilding its
   cross-reference table and hands back whatever pages survived, which is why grading one
   would mark a student on a fraction of their work. Over all 519 copies stored by every
   run on this machine, 13 came back repaired and not one had ever graded.

2. Mathpix answers "Internal error" for one particular page over and over while reading
   every other page of the same booklet. A 17-page Class 12 Biology sheet failed on its
   page 11 in two separate runs, so repeating the whole copy can never clear it. The same
   pixels encoded afresh can.

3. The proxy answers 500 with an HTML error page. It was never retried, so the workflow
   retried the entire copy instead, re-reading every good page. One of the two copies this
   hit was a 2-page sheet sending 250 and 440 KB, so size was not the cause.

Offline: the PDFs are built here and the proxy is a stub. Nothing is downloaded, no paid
call is made and no run folder is read.
"""
from __future__ import annotations

import io
import os
import sys
import unittest
from types import SimpleNamespace as NS

import fitz
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mathpix  # noqa: E402
import pdf_safety  # noqa: E402
import pw_access  # noqa: E402


def healthy_pdf(pages: int = 6) -> bytes:
    """A photographed answer sheet with a sound cross-reference table."""
    with fitz.open() as doc:
        for number in range(pages):
            page = doc.new_page()
            shot = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 360, 480))
            shot.set_rect(shot.irect, (240 - number, 238, 232))
            for y in range(0, 480, 11):  # ink, so the page does not compress to nothing
                shot.set_rect(fitz.IRect(10, y, 350, y + 3), (40, 40, 60))
            page.insert_image(page.rect, pixmap=shot)
        return doc.tobytes(deflate=True)


def truncated_pdf(pages: int = 6, keep: float = 0.7) -> bytes:
    """An upload cut short: some of the body is there, the table at the end is not.

    This is the shape measured on the portal, down to the missing %%EOF.
    """
    whole = healthy_pdf(pages)
    cut = whole[:int(len(whole) * keep)]
    assert b"%%EOF" not in cut[-2048:], "the fixture must be missing its end marker"
    return cut


def png(width: int = 80, height: int = 110) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (250, 250, 248)).save(buf, format="PNG")
    return buf.getvalue()


class DamagedUploadTests(unittest.TestCase):
    def test_a_truncated_upload_is_named_as_one(self):
        reason = pdf_safety.damaged_upload_reason(truncated_pdf(), "copy.pdf")
        self.assertIn("did not upload completely", reason)
        self.assertIn("upload the answer sheet again", reason.lower())

    def test_the_wording_is_the_one_a_student_can_act_on(self):
        reason = pdf_safety.damaged_upload_reason(truncated_pdf(), "copy.pdf")
        self.assertNotIn(";", reason)
        self.assertNotIn(" - ", reason)
        self.assertNotIn("—", reason)
        # It must not read as machine output, and must not blame the student.
        for word in ("xref", "MuPDF", "startxref", "error", "invalid"):
            self.assertNotIn(word.lower(), reason.lower())

    def test_a_healthy_upload_is_left_alone(self):
        self.assertEqual(pdf_safety.damaged_upload_reason(healthy_pdf(), "copy.pdf"), "")

    def test_a_healthy_upload_of_one_page_is_left_alone(self):
        self.assertEqual(pdf_safety.damaged_upload_reason(healthy_pdf(1), "copy.pdf"), "")

    def test_what_is_not_a_pdf_is_left_to_the_reader(self):
        self.assertEqual(pdf_safety.damaged_upload_reason(b"", "copy.pdf"), "")
        self.assertEqual(pdf_safety.damaged_upload_reason(b"not a pdf", "copy.pdf"), "")
        self.assertEqual(pdf_safety.damaged_upload_reason(healthy_pdf(), "photo.jpg"), "")

    def test_a_file_that_will_not_open_at_all_is_not_claimed_here(self):
        """grader.pdf_or_image_to_pngs already reports that one, in its own words."""
        self.assertEqual(pdf_safety.damaged_upload_reason(b"%PDF-1.4\nrubbish", "copy.pdf"), "")

    def test_why_a_damaged_upload_is_refused_instead_of_part_graded(self):
        """MuPDF hands back a page list that looks complete while the writing on those
        pages is gone, and nothing in the file says how much is missing. Measured on the
        real copy of 30 Nov 2026: 8 pages survived carrying 0.0 megapixels of image
        between them. Grading that would mark a student on blank paper.
        """
        broken = truncated_pdf(pages=12)
        with fitz.open(stream=broken, filetype="pdf") as doc:
            self.assertTrue(doc.is_repaired)
            self.assertEqual(doc.page_count, 12, "the page list still looks complete")
            blank = sum(1 for page in doc if not page.get_images(full=True))
        self.assertGreater(blank, 0,
                           "the fixture must lose written content, not just its end marker")


class RefusedBeforeAnythingIsPaidForTests(unittest.TestCase):
    def batch(self, category="school"):
        return {"cfg": NS(category=category, exam_type="school"), "qp_pngs": [],
                "ak_pngs": None, "ak_text": None, "marks_scheme": None}

    def orienter(self, cfg, usage):
        def orient(data, name):
            raise AssertionError("the copy was straightened before it was refused")
        return orient

    def test_a_damaged_upload_is_refused_before_the_copy_is_straightened(self):
        import grading_engine  # noqa: PLC0415
        from strict_grading import StrictGradeError  # noqa: PLC0415

        def grade(**kwargs):
            raise AssertionError("grade_sheet was reached")

        with self.assertRaises(StrictGradeError) as refused:
            grading_engine.grade_copy(self.batch(), "copy.pdf", truncated_pdf(),
                                      orienter=self.orienter, grade=grade)
        self.assertEqual(refused.exception.code, "DAMAGED_UPLOAD")

    def test_a_typed_category_is_not_exempt_from_this_one(self):
        """PW Skills accepts typed work. It does not accept a file cut in half."""
        import grading_engine  # noqa: PLC0415
        from strict_grading import StrictGradeError  # noqa: PLC0415

        with self.assertRaises(StrictGradeError) as refused:
            grading_engine.grade_copy(self.batch("innovation"), "copy.pdf", truncated_pdf(),
                                      orienter=self.orienter, grade=lambda **kw: None)
        self.assertEqual(refused.exception.code, "DAMAGED_UPLOAD")

    def test_a_healthy_copy_still_reaches_the_straightening(self):
        import grading_engine  # noqa: PLC0415

        class Reached(Exception):
            pass

        def orienter(cfg, usage):
            def orient(data, name):
                raise Reached()
            return orient

        with self.assertRaises(Reached):
            grading_engine.grade_copy(self.batch(), "copy.pdf", healthy_pdf(),
                                      orienter=orienter, grade=lambda **kw: None)

    def test_the_gate_in_grade_sheet_runs_before_the_file_is_rewritten(self):
        """_render_copy may mend the PDF through pdf_safety.repair, and a mended file no
        longer shows the broken table the check reads."""
        import inspect  # noqa: PLC0415

        import pipeline  # noqa: PLC0415
        body = inspect.getsource(pipeline.grade_sheet)
        self.assertLess(body.index("damaged_upload_reason("), body.index("_render_copy(sa_bytes"))

    def test_the_code_posts_a_rejection_instead_of_skipping(self):
        import server  # noqa: PLC0415
        self.assertIn("DAMAGED_UPLOAD", server._REJECTED_UPLOAD_CODES)


class MathpixPageRetryTests(unittest.TestCase):
    """A page that fails is read again by itself, not by repeating the whole copy."""

    def setUp(self):
        self.sent: list[tuple[str, int]] = []
        self.slept: list[float] = []
        self._ocr = pw_access.mathpix_ocr
        self._sleep = mathpix.time.sleep
        mathpix.time.sleep = self.slept.append

    def tearDown(self):
        pw_access.mathpix_ocr = self._ocr
        mathpix.time.sleep = self._sleep

    def serve(self, *replies):
        """Answer each successive call with the next reply; a reply may be an exception."""
        queue = list(replies)

        def mathpix_ocr(token, *, request, filename="", count=1, task_id="", **kw):
            src = request["src"]
            self.sent.append((src.split(";")[0].replace("data:", ""), len(src)))
            reply = queue.pop(0) if queue else {"text": "last", "line_data": []}
            if isinstance(reply, Exception):
                raise reply
            return reply

        pw_access.mathpix_ocr = mathpix_ocr

    def read(self):
        return mathpix.ocr_page(png(), 11, google_token="t", task_id="task", filename="copy.pdf")

    def good(self):
        return {"text": "Ans 3 newton", "line_data": [
            {"type": "text", "text": "Ans 3 newton", "cnt": [[1, 1], [50, 1], [50, 20], [1, 20]]}]}

    def test_a_hard_page_error_is_read_again_with_the_page_re_encoded(self):
        self.serve({"error": "Internal error"}, self.good())
        page = self.read()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[1][0], "image/jpeg", "the second send must be new bytes")
        self.assertNotEqual(self.sent[0][1], self.sent[1][1])
        self.assertEqual([ln.text for ln in page.lines], ["Ans 3 newton"])

    def test_a_page_that_fails_twice_still_raises(self):
        self.serve({"error": "Internal error"}, {"error": "Internal error"})
        with self.assertRaises(RuntimeError) as failed:
            self.read()
        self.assertIn("page 11", str(failed.exception))
        self.assertEqual(len(self.sent), 2, "one retry, not a loop")

    def test_a_page_with_nothing_on_it_still_degrades_without_a_retry(self):
        self.serve({"error": "Content not found",
                    "error_info": {"id": "image_no_content"}})
        self.assertEqual(self.read().lines, [])
        self.assertEqual(len(self.sent), 1, "a blank page must not be paid for twice")

    def test_a_re_encoded_page_with_nothing_on_it_still_degrades(self):
        """The retry must not cost a page the graceful empty read it would have had."""
        self.serve({"error": "Internal error"},
                   {"error": "Content not found", "error_info": {"id": "image_no_content"}})
        self.assertEqual(self.read().lines, [])
        self.assertEqual(len(self.sent), 2)

    def test_a_credential_error_is_never_retried(self):
        self.serve({"error": "app_key unauthorized"}, self.good())
        with self.assertRaises(RuntimeError):
            self.read()
        self.assertEqual(len(self.sent), 1)

    def test_a_proxy_500_reads_the_same_page_again(self):
        self.serve(pw_access.PWAccessError("mathpix proxy error 500: <!DOCTYPE html>",
                                           status_code=500), self.good())
        page = self.read()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[0], self.sent[1], "the same bytes: the gateway failed")
        self.assertEqual(len(self.slept), 1, "it waits before trying again")
        self.assertEqual([ln.text for ln in page.lines], ["Ans 3 newton"])

    def test_a_proxy_500_that_never_clears_gives_up(self):
        boom = pw_access.PWAccessError("mathpix proxy error 500", status_code=500)
        self.serve(boom, boom, boom, self.good())
        with self.assertRaises(pw_access.PWAccessError):
            self.read()
        self.assertEqual(len(self.sent), mathpix._PROXY_RETRY_ATTEMPTS)

    def test_a_bad_request_is_not_retried(self):
        """400 means the input is wrong, and sending it again cannot help."""
        self.serve(pw_access.PWAccessError("mathpix proxy error 400", status_code=400),
                   self.good())
        with self.assertRaises(pw_access.PWAccessError):
            self.read()
        self.assertEqual(len(self.sent), 1)

    def test_a_used_up_budget_is_not_retried(self):
        self.serve(pw_access.PWAccessError("mathpix proxy error 422", status_code=422),
                   self.good())
        with self.assertRaises(pw_access.PWAccessError):
            self.read()
        self.assertEqual(len(self.sent), 1)


class ReencodeTests(unittest.TestCase):
    def test_the_re_encoded_page_keeps_its_pixel_size(self):
        """Bounding boxes come back in sent-image pixels, so changing the geometry would
        move every mark on the page."""
        original = png(321, 457)
        again = mathpix._reencode_for_ocr(original)
        self.assertIsNotNone(again)
        data, mime = again
        self.assertEqual(mime, "image/jpeg")
        with Image.open(io.BytesIO(data)) as got:
            self.assertEqual(got.size, (321, 457))

    def test_bytes_it_cannot_read_give_nothing_back(self):
        self.assertIsNone(mathpix._reencode_for_ocr(b"not an image"))


if __name__ == "__main__":
    unittest.main()
