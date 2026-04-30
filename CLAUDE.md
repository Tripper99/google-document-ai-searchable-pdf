# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Converts PDFs into searchable PDFs using Google Cloud Document AI OCR. The tool uploads a PDF to GCS, runs batch OCR via Document AI, then overlays invisible text onto the original PDF images using hOCR output.

## Commands

```bash
# Activate virtualenv (Python 3.9.22 per .tool-versions)
source venv/bin/activate

# Lint (Ruff)
ruff check .
ruff check --fix .

# Run — full pipeline
python cli.py <pdf_path> <output_pdf_path> \
  --project-id PROJECT_ID \
  --location LOCATION \
  --processor-id PROCESSOR_ID \
  --gcs-input-uri gs://bucket/input/ \
  --gcs-output-uri gs://bucket/output/

# Run — OCR only
python cli.py ocr-only <pdf_path> \
  --project-id PROJECT_ID --location LOCATION \
  --processor-id PROCESSOR_ID \
  --gcs-input-uri gs://bucket/input/ \
  --gcs-output-uri gs://bucket/output/

# Run — convert existing OCR results to searchable PDF
python cli.py convert-only <pdf_path> <output_pdf_path> \
  --gcs-output-uri gs://bucket/output/ [--dpi 300]
```

## Architecture

Three modules, each usable standalone or orchestrated by the CLI:

```
cli.py          → Entry point; parses args; routes to full pipeline, ocr-only, or convert-only
document_ai.py  → Uploads PDF to GCS, submits batch Document AI OCR job, waits for completion
overlay.py      → Downloads hOCR shards from GCS, splits by page, renders PDF images,
                  applies invisible text overlay (HocrTransform), merges pages
```

### Data Flow

```
Local PDF
  → [document_ai.py] uploads to GCS, triggers Document AI batch OCR
  → GCS: JSON shards containing hOCR per page
  → [overlay.py] downloads shards via documentai_toolbox, splits hOCR per page,
    converts PDF pages to JPEG (pdf2image), overlays text (ocrmypdf HocrTransform),
    merges per-page PDFs (PyPDF2)
  → Searchable PDF
```

### Key Design Details

- **Caching**: `overlay.py` skips re-rendering if hOCR files and JPEG images already exist locally — useful for reruns after partial failures.
- **Temp files**: Intermediate hOCR files (`page0001-XXX.hocr`) and JPEG images are written to the current working directory. They are cleaned up on success but left on failure.
- **GCS naming**: `document_ai.py` derives a GCS output prefix from the input PDF filename. `overlay.py` reads output shards using `google.cloud.documentai_toolbox`.
- **Async OCR**: Document AI batch jobs are asynchronous; `document_ai.py` blocks on `operation.result()`.
- **hOCR splitting**: `split_hocr_file()` in `overlay.py` parses the multi-page hOCR XML, extracts per-page bbox dimensions, and writes individual `.hocr` files.
- **Bidi support**: `bidi` library is imported in `overlay.py` for right-to-left text handling.

## Dependencies

No `requirements.txt` exists — install manually:

```
google-cloud-documentai
google-cloud-storage
google-cloud-documentai-toolbox
pdf2image
PyPDF2
ocrmypdf
reportlab
Pillow
lxml
python-bidi
```

System dependency: `poppler` (required by `pdf2image`) — install via `brew install poppler`.

## Configuration

Authentication is via `GOOGLE_APPLICATION_CREDENTIALS` environment variable pointing to a service account JSON key. Required GCP resources:
- Document AI processor (OCR type) in the specified location
- GCS bucket for input/output with appropriate IAM permissions

DPI defaults to 300; higher values improve accuracy at the cost of speed and disk space.
