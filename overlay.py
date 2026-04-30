import argparse
from pathlib import Path
from pdf2image import convert_from_path
from google.cloud.documentai_toolbox.wrappers.document import Document
import re
from lxml import etree, html
from PyPDF2 import PdfMerger
from reportlab.pdfgen import canvas as rl_canvas
from PIL import Image as PILImage






def _page_to_searchable_pdf(hocr_file: Path, image_file: Path, output_pdf: Path, dpi: int) -> None:
    """Render one searchable PDF page: background image + invisible text from hOCR."""
    img = PILImage.open(image_file)
    img_w, img_h = img.size
    pdf_w = img_w * 72.0 / dpi
    pdf_h = img_h * 72.0 / dpi

    c = rl_canvas.Canvas(str(output_pdf), pagesize=(pdf_w, pdf_h))
    c.drawImage(str(image_file), 0, 0, width=pdf_w, height=pdf_h)

    with open(hocr_file, 'rb') as f:
        doc = etree.parse(f, html.XHTMLParser())

    # Read the hOCR page coordinate space so we can scale correctly regardless
    # of what internal resolution Document AI used.
    page_els = doc.xpath("//*[contains(@class,'ocr_page')]")
    if not page_els:
        c.save()
        return
    pm = re.search(r'bbox\s+\d+\s+\d+\s+(\d+)\s+(\d+)', page_els[0].get('title', ''))
    if not pm:
        c.save()
        return
    hocr_w, hocr_h = int(pm.group(1)), int(pm.group(2))
    if hocr_w <= 0 or hocr_h <= 0:
        c.save()
        return

    # Scale factors: hOCR pixel → PDF point
    sx = pdf_w / hocr_w
    sy = pdf_h / hocr_h

    def _bbox(el):
        m = re.search(r'bbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)', el.get('title', ''))
        return tuple(map(int, m.groups())) if m else None

    # Sort ocr_line elements by y0, then group those whose y-ranges overlap into
    # "visual rows". Document AI sometimes splits one printed line into multiple
    # blocks with slightly different y0 values. Grouping by y-overlap merges them,
    # then we sort left-to-right (x0) within each row.
    sorted_lines = sorted(
        doc.xpath("//*[contains(@class,'ocr_line')]"),
        key=lambda ln: (_bbox(ln) or (0, 0, 0, 0))[1]
    )
    rows, current_row, row_y1 = [], [], -1
    for line in sorted_lines:
        b = _bbox(line) or (0, 0, 0, 0)
        y0, y1 = b[1], b[3]
        if not current_row or y0 < row_y1:   # overlaps current row → same visual row
            current_row.append(line)
            row_y1 = max(row_y1, y1)
        else:
            rows.append(current_row)
            current_row, row_y1 = [line], y1
    if current_row:
        rows.append(current_row)

    # One BT...ET block per visual row, words connected by relative Td moves
    # (moveCursor). PDFKit follows Td deltas to detect that consecutive words share
    # a baseline; without them it cannot group words into lines and falls back to
    # content-stream order — which breaks copy-paste. Horizontal scaling uses the
    # Tz operator (setHorizScale) rather than the Tm matrix a-component so that
    # PDFKit reads the word-start position directly from the Td/Tm translation.
    # This mirrors the fix in ocrmypdf v5.7 that resolved macOS Preview ordering.
    for row in rows:
        row_words = []
        for line in sorted(row, key=lambda ln: (_bbox(ln) or (0, 0, 0, 0))[0]):
            for word in line.xpath(".//*[contains(@class,'ocrx_word')]"):
                text = ''.join(word.itertext()).strip()
                if not text:
                    continue
                bbox = _bbox(word)
                if not bbox:
                    continue
                x0, y0, x1, y1 = bbox
                row_words.append((x0, y0, x1, y1, text))
        row_words.sort(key=lambda w: w[0])
        if not row_words:
            continue

        t = c.beginText()
        t.setTextRenderMode(3)
        prev_x = prev_y = None

        for x0, y0, x1, y1, text in row_words:
            box_w = (x1 - x0) * sx
            box_h = (y1 - y0) * sy
            if box_w <= 0 or box_h <= 0:
                continue
            font_size = max(box_h * 0.75, 1.0)
            pdf_x = x0 * sx
            pdf_y = pdf_h - y1 * sy  # flip y-axis (hOCR top-down, PDF bottom-up)
            text_width = c.stringWidth(text, "Helvetica", font_size)
            if text_width <= 0:
                continue
            t.setFont("Helvetica", font_size)
            t.setHorizScale((box_w / text_width) * 100)
            if prev_x is None:
                t.setTextOrigin(pdf_x, pdf_y)
            else:
                t.moveCursor(pdf_x - prev_x, pdf_y - prev_y)
            t.textOut(text)
            prev_x = pdf_x
            prev_y = pdf_y
        c.drawText(t)

    c.save()


def split_hocr_file(hocr_string: str, output_dir: Path) -> list[Path]:
    """
    Splits a multi-page hOCR string into individual hOCR files,
    including page dimensions, and saves them to the specified directory.

    Args:
        hocr_string (str): The content of the hOCR file as a string.
        output_dir (Path): The directory where the split hOCR files will be saved.

    Returns:
        list[Path]: A list of paths to the newly created single-page hOCR files.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    created_files = []

    try:
        # Parse the hOCR string
        parser = html.XHTMLParser()
        doc = etree.fromstring(hocr_string.encode('utf-8'), parser)
        
        # Find all page elements
        pages = doc.xpath("//*[@class='ocr_page']")

        if not pages:
            print("No 'ocr_page' elements found in the hOCR string. No files will be split.")
            return []

        print(f"Found {len(pages)} pages in the hOCR string.")

        # Get the original head content to include in each split file
        original_head = doc.xpath("/html/head")
        head_content = original_head[0] if original_head else None

        for i, page in enumerate(pages):
            page_number = i + 1
            output_file_name = f"page0001-{page_number:03d}.hocr"
            output_file_path = output_dir / output_file_name
            
            # Create a new HTML document for the single page
            new_doc = etree.Element("html")
            head = etree.SubElement(new_doc, "head")
            body = etree.SubElement(new_doc, "body")
            
            # Copy original head content to the new document
            if head_content is not None:
                for child in head_content:
                    head.append(child)

            # Extract page dimensions
            bbox_title = page.get("title")
            if not bbox_title:
                print(f"Warning: Page {page_number} is missing title attribute")
                continue

            match = re.search(r'bbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)', bbox_title)
            if not match:
                print(f"Warning: Page {page_number} has invalid bbox format in title: {bbox_title}")
                continue

            x0, y0, x1, y1 = map(int, match.groups())
            width = x1 - x0
            height = y1 - y0

            if width <= 0 or height <= 0:
                print(f"Warning: Page {page_number} has invalid dimensions: width={width}, height={height}")
                continue

            print(f"Page {page_number} dimensions: width={width}, height={height}")
            
            # Create a new ocr_page div with the correct title attribute
            new_page = etree.Element("div", {
                "class": "ocr_page",
                "id": f"page_{page_number}",
                "title": f"bbox 0 0 {width} {height}; image 'page_{page_number:04d}.jpg'"
            })
            
            # Copy all children from the original page to the new page
            for child in page:
                new_page.append(child)
            
            # Append the new page to the body
            body.append(new_page)

            # Write the new single-page hOCR file
            hocr_content = etree.tostring(new_doc, pretty_print=True, encoding='utf-8', doctype='<!DOCTYPE html>')
            with open(output_file_path, "wb") as f:
                f.write(hocr_content)
            
            # Debug: Print the first hOCR file content
            if i == 0:
                print("\nFirst hOCR file content:")
                print(hocr_content.decode('utf-8'))
            
            print(f"Saved {output_file_path} with dimensions: width={width}, height={height}")
            created_files.append(output_file_path)

    except etree.XMLSyntaxError as e:
        print(f"Error parsing HOCR string: {e}")
    except Exception as e:
        print(f"An unexpected error occurred: {e}")
        
    return created_files

def create_searchable_pdf_from_shards(
    pdf_path: Path,
    docai_gcs_uri: str,
    output_pdf_path: Path,
    dpi: int = 300,
    progress_callback=None,
    work_dir: Path = None,
):
    """
    Creates a searchable PDF from a PDF and its corresponding sharded
    Google Document AI JSON output from Google Cloud Storage.

    Args:
        pdf_path (Path): The path to the input PDF file.
        docai_gcs_uri (str): The GCS URI (e.g., 'gs://bucket/path/to/shards/') to the sharded Document AI JSON output.
        output_pdf_path (Path): The path to save the generated searchable PDF.
        dpi (int, optional): The resolution to use for rendering the PDF pages. Defaults to 300.
        work_dir (Path, optional): Directory for intermediate files. Defaults to cwd.
    """
    if work_dir is None:
        work_dir = Path.cwd()
    work_dir.mkdir(parents=True, exist_ok=True)

    # Generate hOCR filename based on input PDF name
    hocr_filename = f"{pdf_path.stem}.hocr"
    hocr_path = work_dir / hocr_filename

    # Create images directory based on PDF name
    images_dir = work_dir / f"{pdf_path.stem}_images"
    images_dir.mkdir(exist_ok=True)

    # Create hOCR directory for split files
    hocr_dir = work_dir / f"{pdf_path.stem}_hocr"
    hocr_dir.mkdir(exist_ok=True)

    # Create temporary directory for individual PDFs
    temp_pdf_dir = work_dir / f"{pdf_path.stem}_temp_pdfs"
    temp_pdf_dir.mkdir(exist_ok=True)

    # Check if hOCR files already exist
    existing_hocr_files = sorted(hocr_dir.glob("page_*.hocr"))
    if existing_hocr_files:
        print(f"Found existing hOCR files in {hocr_dir}")
        hocr_files = existing_hocr_files
    else:
        # Check if main hOCR file exists
        if hocr_path.exists():
            print(f"hOCR file already exists at: {hocr_path}")
            hocr_string = hocr_path.read_text(encoding="utf-8")
        else:
            print(f"Loading and merging sharded Document AI JSON from: {docai_gcs_uri}")
            
            # The from_gcs method automatically handles merging sharded JSON files.
            input_bucket_name = docai_gcs_uri.split("gs://")[1].split("/")[0]
            input_blob_prefix = "/".join(docai_gcs_uri.split("gs://")[1].split("/")[1:])
            
            wrapped_document = Document.from_gcs(gcs_bucket_name=input_bucket_name, gcs_prefix=input_blob_prefix)

            print("Converting Document AI output to hOCR format...")
            hocr_string = wrapped_document.export_hocr_str(title=hocr_filename)
            
            # Save main hOCR to local file
            print(f"Saving hOCR to: {hocr_path}")
            with open(hocr_path, "w", encoding="utf-8") as f:
                f.write(hocr_string)
        
        # Split the hOCR file into individual pages
        print("Splitting hOCR file into individual pages...")
        hocr_files = split_hocr_file(hocr_string, hocr_dir)

    # Check if images already exist
    existing_images = sorted(images_dir.glob("page*.jpg"))
    if not existing_images:
        print(f"Converting PDF pages to images with DPI={dpi}...")
        print(f"PDF path: {pdf_path}")
        convert_from_path(pdf_path, dpi=dpi, output_folder=images_dir, fmt='jpg', output_file="page")
        existing_images = sorted(images_dir.glob("page*.jpg"))
    else:
        print(f"Found existing images in {images_dir}")

    # Process all pages using HocrTransform
    print("Processing hOCR with HocrTransform for all pages...")
    if progress_callback:
        progress_callback('overlay_start', len(hocr_files))
    temp_pdf_files = []

    for i, (hocr_file, image_file) in enumerate(zip(hocr_files, existing_images)):
        if progress_callback:
            progress_callback('page', i + 1, len(hocr_files))
        print(f"Processing page {i+1}/{len(hocr_files)}")
        temp_pdf_path = temp_pdf_dir / f"page_{i+1:04d}.pdf"

        print(f"Hocr file: {hocr_file}")
        print(f"Image file: {image_file}")
        print(f"Creating searchable PDF for page {i+1}...")
        _page_to_searchable_pdf(hocr_file, image_file, temp_pdf_path, dpi)
        temp_pdf_files.append(temp_pdf_path)

    # Merge all PDFs
    if progress_callback:
        progress_callback('merge')
    print("Merging all PDF pages...")
    merger = PdfMerger()
    for pdf_file in temp_pdf_files:
        merger.append(str(pdf_file))
    
    # Write the merged PDF
    merger.write(str(output_pdf_path))
    merger.close()
    
    # Clean up temporary files
    print("Cleaning up temporary files...")
    for pdf_file in temp_pdf_files:
        pdf_file.unlink()
    temp_pdf_dir.rmdir()
    
    print(f"Successfully created searchable PDF: {output_pdf_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Create a searchable PDF from a PDF and sharded Google Document AI JSON output."
    )
    parser.add_argument("pdf_path", type=Path, help="Path to the input PDF file.")
    parser.add_argument(
        "docai_gcs_uri",
        type=str,
        help="GCS URI (e.g., 'gs://bucket/path/to/shards/') to the sharded Document AI JSON output.",
    )
    parser.add_argument(
        "output_pdf_path", type=Path, help="Path to save the output searchable PDF file."
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="Resolution for rendering PDF pages to images.",
    )

    args = parser.parse_args()

    create_searchable_pdf_from_shards(
        args.pdf_path, args.docai_gcs_uri, args.output_pdf_path, args.dpi
    )