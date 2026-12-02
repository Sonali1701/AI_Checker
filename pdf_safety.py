"""Learners' PDFs that MuPDF refuses, made usable before a paid check is spent on them.

From the Autopilot of 9 Nov 2026, where each of these failed three attempts and was skipped:
  * blank pages among the written ones: PyMuPDF's show_pdf_page refuses a page with no
    content, so the copy failed at its very last step, after the check had been paid for;
  * pages whose /Parent is the page itself ("cycle in resources");
  * an image whose transparency mask has lost its data ("object is not a stream");
  * a file whose object numbers break copying a page ("source object number out of range");
  * a page 84 x 112 inches, 211 million pixels at 150 dpi.

A healthy file is never rewritten: repair() runs only after a page has been refused.
"""
from __future__ import annotations

import re

import fitz

# 150 dpi on A4 is 2 million pixels, so this only ever touches a page drawn very large.
# PIL refuses 179 million pixels outright.
MAX_PAGE_PIXELS = 40_000_000
_XREF = re.compile(r"(\d+) 0 R")


def capped_dpi(page, dpi):
    """The resolution to draw this page at: as asked, unless the image would be enormous."""
    pixels = page.rect.width * page.rect.height * (dpi / 72) ** 2
    return dpi if pixels <= MAX_PAGE_PIXELS else max(36, int(dpi * (MAX_PAGE_PIXELS / pixels) ** .5))


def show_source_page(target, rect, source, number, **options):
    """show_pdf_page, leaving the area white when the source page has nothing on it."""
    if not source[number].get_contents():
        return False
    target.show_pdf_page(rect, source, number, **options)
    return True


def every_page_copies(data):
    """True when each page of this PDF can be copied onto another page, as the checked
    copy is built. Tried before the paid check, not found out after it."""
    scratch = fitz.open()
    try:
        with fitz.open(stream=data, filetype="pdf") as document:
            for number in range(document.page_count):
                page = scratch.new_page()
                show_source_page(page, page.rect, document, number)
    except Exception:  # noqa: BLE001 - any refusal means the same thing here
        return False
    finally:
        scratch.close()
    return True


def _pages_node(document):
    found = _XREF.fullmatch(document.xref_get_key(document.pdf_catalog(), "Pages")[1])
    return int(found.group(1)) if found else 0


def _fix_page_parent(document, xref, root):
    kind, value = document.xref_get_key(xref, "Parent")
    if kind == "xref" and root:
        parent = int(_XREF.fullmatch(value).group(1))
        if parent == xref or document.xref_get_key(parent, "Type")[1] != "/Pages":
            document.xref_set_key(xref, "Parent", f"{root} 0 R")


def _fix_image_masks(document):
    """An image whose mask is not a stream stops its whole page. The image stays, unmasked."""
    for xref in range(1, document.xref_length()):
        if document.xref_get_key(xref, "Subtype")[1] != "/Image":
            continue
        for key in ("SMask", "Mask"):
            kind, value = document.xref_get_key(xref, key)
            if kind == "xref" and not document.xref_is_stream(int(_XREF.fullmatch(value).group(1))):
                document.xref_set_key(xref, key, "null")


def repair(data):
    """The PDF with the damage above mended, the learner's own content kept. Saving also
    renumbers the objects. A file this cannot mend comes back as it would be read anyway,
    and the caller's next attempt fails as before: a copy is never checked with a page
    silently missing."""
    with fitz.open(stream=data, filetype="pdf") as document:
        if document.needs_pass:
            return data
        root = _pages_node(document)
        for number in range(document.page_count):
            _fix_page_parent(document, document.page_xref(number), root)
        _fix_image_masks(document)
        return document.tobytes(garbage=3)


# The sentence a student reads for an upload that did not arrive whole. The project's own
# voice for this is already in grader.pdf_or_image_to_pngs for a 0-byte file: ask for the
# file again, in plain words, and do not blame them for it.
DAMAGED_UPLOAD_MESSAGE = (
    "This file did not upload completely, so it cannot be read. Please upload the answer "
    "sheet again and make sure the upload finishes. No marks were given for this attempt.")


def damaged_upload_reason(data: bytes, filename: str) -> str:
    """Why this upload is an incomplete or damaged PDF, or "" when it reads as it should.

    The test is whether MuPDF had to REBUILD the cross-reference table to open the file
    at all. That only happens when the table is missing or points at bytes that are not
    there, which is what an upload cut short leaves behind.

    MEASURED 2026-11-30, over all 519 copies stored by every run on this machine: 13 came
    back repaired, and not one of them belongs to a run where any copy graded and
    uploaded. The other 506 opened without a rebuild. So this has caught 13 copies and
    cost nothing, and 10 of the 13 had been skipped silently on earlier days.

    Confirmed against the portal the same day, with HEAD on three of them: the portal's
    own Content-Length equals the bytes we stored (24,576 / 204,800 / 13,960,416), so the
    file is short at the source and the download is doing its job. One of the three has no
    %PDF header at all and says startxref 27787852 while being 13,960,416 bytes long.

    A damaged file is refused rather than part-graded on purpose. MuPDF will happily hand
    back the pages that survived (8 of them for a copy whose images are all gone, 0.0
    megapixels in total), and grading those would quietly mark a student on a fraction of
    their work. There is no way to tell from the wreckage how many pages are missing.
    """
    if not str(filename or "").lower().endswith(".pdf") or not data:
        return ""
    try:
        with fitz.open(stream=data, filetype="pdf") as document:
            if document.needs_pass or not document.is_repaired:
                return ""
            pages = document.page_count
    except Exception:  # noqa: BLE001 - a file that will not open at all is the caller's to report
        return ""
    # Logged so a run can be audited afterwards without the file in hand.
    tail = bytes(data[-2048:])
    marker = data.rfind(b"startxref")
    says = ""
    if marker >= 0:
        digits = bytes(data[marker + 9:marker + 40]).split()
        if digits and digits[0].isdigit():
            says = f", startxref says {int(digits[0]):,}"
    print(f"[pdf] {filename or 'sheet'}: the cross-reference table had to be rebuilt to open "
          f"this file, so the upload is incomplete. {len(data):,} bytes{says}, "
          f"{'no ' if b'%%EOF' not in tail else ''}end-of-file marker, "
          f"{'no ' if data[:5] != b'%PDF-' else ''}PDF header, {pages} page(s) survived",
          flush=True)
    return DAMAGED_UPLOAD_MESSAGE
