# TODO — Reading Order Bug (RESOLVED)

## Resolution (2026-04-30)

The bug was in **PDF Studio 2024**, not in the code. The PDF content stream
order was correct all along (confirmed by `pdftotext -layout` which extracted
text in correct order). PDF Exchange (Windows) and Stirling PDF (macOS) both
extract text correctly.

The code was improved during investigation to use the industry-standard
approach for searchable PDF text layers: **one BT...ET block per visual row
with relative Td moves between words and Tz for horizontal scaling.** This
matches the ocrmypdf pattern and is more compatible across viewers than the
original cm-outside-BT per-word approach.

## Original problem description (for reference)

Copy-pasting text from the searchable PDF in PDF Studio 2024 gave wrong
sentence order. Root cause: PDF Studio 2024 has a faulty spatial text
re-sort algorithm that cannot reliably group words into lines.

The hOCR produced by Document AI was correct throughout. The PDF stream
order was correct throughout. No code bug existed.
