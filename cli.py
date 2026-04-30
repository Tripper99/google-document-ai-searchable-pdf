import argparse
import math
import os
import shutil
import tempfile
from pathlib import Path
from PyPDF2 import PdfReader, PdfWriter, PdfMerger
from document_ai import batch_process_document_ocr
from overlay import create_searchable_pdf_from_shards

CHUNK_SIZE = 15  # Document AI page limit per document

def process_pdf_to_searchable(
    pdf_path: str,
    project_id: str,
    location: str,
    processor_id: str,
    gcs_input_uri: str,
    gcs_output_uri: str,
    output_pdf_path: str,
    dpi: int = 300,
    progress_callback=None,
    work_dir: Path = None,
):
    """
    Complete pipeline: OCR processing followed by searchable PDF creation.
    
    Args:
        pdf_path: Path to the input PDF file
        project_id: Google Cloud project ID
        location: Google Cloud region
        processor_id: Document AI processor ID
        gcs_input_uri: GCS URI for input folder
        gcs_output_uri: GCS URI for output folder
        output_pdf_path: Path for the final searchable PDF
        dpi: Resolution for rendering PDF pages
    """
    # Each document gets its own GCS output subfolder to avoid shard collisions
    doc_gcs_output = gcs_output_uri.rstrip('/') + '/' + Path(pdf_path).stem + '/'

    print("=== Starting OCR Processing ===")

    # Step 1: Run OCR processing
    batch_process_document_ocr(
        project_id=project_id,
        location=location,
        processor_id=processor_id,
        gcs_input_uri=gcs_input_uri,
        gcs_output_uri=doc_gcs_output,
        local_file_path=pdf_path,
        progress_callback=progress_callback,
    )

    print("\n=== Starting Searchable PDF Creation ===")

    if work_dir is None:
        work_dir = Path(tempfile.gettempdir()) / "docai_searchable_pdf" / Path(pdf_path).stem

    # Step 2: Create searchable PDF from OCR results
    create_searchable_pdf_from_shards(
        pdf_path=Path(pdf_path),
        docai_gcs_uri=doc_gcs_output,
        output_pdf_path=Path(output_pdf_path),
        dpi=dpi,
        progress_callback=progress_callback,
        work_dir=work_dir,
    )
    
    print(f"\n=== Complete! Searchable PDF created: {output_pdf_path} ===")

def convert_large_pdf_in_chunks(
    pdf_path: str,
    gcs_output_uri: str,
    output_pdf_path: str,
    dpi: int = 300,
    progress_callback=None,
):
    """Overlay-only pass for a large PDF: re-splits locally, reads existing GCS chunk outputs."""
    pdf_path_obj = Path(pdf_path)
    pdf_stem = pdf_path_obj.stem

    reader = PdfReader(pdf_path)
    total_pages = len(reader.pages)
    num_chunks = math.ceil(total_pages / CHUNK_SIZE)

    if progress_callback:
        progress_callback('split_start', total_pages, num_chunks)
    print(f"PDF has {total_pages} pages → {num_chunks} chunks.")

    base_tmp = Path(tempfile.gettempdir()) / "docai_searchable_pdf"
    chunk_dir = base_tmp / f"{pdf_stem}_chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)

    chunk_paths = []
    for i in range(num_chunks):
        start = i * CHUNK_SIZE
        end = min(start + CHUNK_SIZE, total_pages)
        writer = PdfWriter()
        for page_num in range(start, end):
            writer.add_page(reader.pages[page_num])
        chunk_path = chunk_dir / f"{pdf_stem}_chunk_{i+1:03d}.pdf"
        with open(chunk_path, 'wb') as f:
            writer.write(f)
        chunk_paths.append(chunk_path)
        print(f"Split chunk {i+1}/{num_chunks}: pages {start+1}–{end}")

    chunk_output_pdfs = []
    for i, chunk_path in enumerate(chunk_paths):
        chunk_num = i + 1
        if progress_callback:
            progress_callback('chunk_start', chunk_num, num_chunks)
        print(f"\n=== Chunk {chunk_num}/{num_chunks} ===")

        chunk_gcs_output = gcs_output_uri.rstrip('/') + f"/chunk_{chunk_num:03d}/"
        chunk_output_pdf = chunk_dir / f"{pdf_stem}_chunk_{chunk_num:03d}_searchable.pdf"
        chunk_work_dir = base_tmp / f"{pdf_stem}_chunk_{chunk_num:03d}_work"

        create_searchable_pdf_from_shards(
            pdf_path=chunk_path,
            docai_gcs_uri=chunk_gcs_output,
            output_pdf_path=chunk_output_pdf,
            dpi=dpi,
            progress_callback=progress_callback,
            work_dir=chunk_work_dir,
        )
        chunk_output_pdfs.append(chunk_output_pdf)

        if progress_callback:
            progress_callback('chunk_done', chunk_num, num_chunks)

    if progress_callback:
        progress_callback('merge_chunks', num_chunks)
    print(f"\nMerging {num_chunks} searchable PDFs…")
    merger = PdfMerger()
    for pdf_file in chunk_output_pdfs:
        merger.append(str(pdf_file))
    merger.write(output_pdf_path)
    merger.close()

    print("Cleaning up…")
    shutil.rmtree(chunk_dir, ignore_errors=True)
    for i in range(num_chunks):
        shutil.rmtree(base_tmp / f"{pdf_stem}_chunk_{i+1:03d}_work", ignore_errors=True)

    print(f"\n=== Complete! Searchable PDF created: {output_pdf_path} ===")


def process_large_pdf_in_chunks(
    pdf_path: str,
    project_id: str,
    location: str,
    processor_id: str,
    gcs_input_uri: str,
    gcs_output_uri: str,
    output_pdf_path: str,
    dpi: int = 300,
    progress_callback=None,
):
    """Split a large PDF into ≤15-page chunks, OCR each, then merge into one searchable PDF."""
    pdf_path_obj = Path(pdf_path)
    pdf_stem = pdf_path_obj.stem

    reader = PdfReader(pdf_path)
    total_pages = len(reader.pages)
    num_chunks = math.ceil(total_pages / CHUNK_SIZE)

    if progress_callback:
        progress_callback('split_start', total_pages, num_chunks)
    print(f"PDF has {total_pages} pages → {num_chunks} chunks of up to {CHUNK_SIZE} pages each.")

    # Each document gets its own GCS output subfolder; chunks go underneath
    doc_gcs_output_base = gcs_output_uri.rstrip('/') + '/' + pdf_stem + '/'

    # Split into chunk PDFs — all temp work goes under system temp
    base_tmp = Path(tempfile.gettempdir()) / "docai_searchable_pdf"
    chunk_dir = base_tmp / f"{pdf_stem}_chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_paths = []
    for i in range(num_chunks):
        start = i * CHUNK_SIZE
        end = min(start + CHUNK_SIZE, total_pages)
        writer = PdfWriter()
        for page_num in range(start, end):
            writer.add_page(reader.pages[page_num])
        chunk_path = chunk_dir / f"{pdf_stem}_chunk_{i+1:03d}.pdf"
        with open(chunk_path, 'wb') as f:
            writer.write(f)
        chunk_paths.append(chunk_path)
        print(f"Split chunk {i+1}/{num_chunks}: pages {start+1}–{end}")

    # Process each chunk through the full pipeline
    chunk_output_pdfs = []
    for i, chunk_path in enumerate(chunk_paths):
        chunk_num = i + 1
        if progress_callback:
            progress_callback('chunk_start', chunk_num, num_chunks)
        print(f"\n=== Chunk {chunk_num}/{num_chunks} ===")

        chunk_gcs_input = gcs_input_uri.rstrip('/') + f"/chunk_{chunk_num:03d}/"
        chunk_gcs_output = doc_gcs_output_base.rstrip('/') + f"/chunk_{chunk_num:03d}/"
        chunk_output_pdf = chunk_dir / f"{pdf_stem}_chunk_{chunk_num:03d}_searchable.pdf"
        chunk_work_dir = base_tmp / f"{pdf_stem}_chunk_{chunk_num:03d}_work"

        process_pdf_to_searchable(
            pdf_path=str(chunk_path),
            project_id=project_id,
            location=location,
            processor_id=processor_id,
            gcs_input_uri=chunk_gcs_input,
            gcs_output_uri=chunk_gcs_output,
            output_pdf_path=str(chunk_output_pdf),
            dpi=dpi,
            progress_callback=progress_callback,
            work_dir=chunk_work_dir,
        )
        chunk_output_pdfs.append(chunk_output_pdf)

        if progress_callback:
            progress_callback('chunk_done', chunk_num, num_chunks)

    # Merge all chunk searchable PDFs
    if progress_callback:
        progress_callback('merge_chunks', num_chunks)
    print(f"\nMerging {num_chunks} searchable PDFs into final output…")
    merger = PdfMerger()
    for pdf_file in chunk_output_pdfs:
        merger.append(str(pdf_file))
    merger.write(output_pdf_path)
    merger.close()

    # Clean up all temp work — chunk PDFs and per-chunk work dirs are all under base_tmp
    print("Cleaning up temporary chunk files…")
    shutil.rmtree(chunk_dir, ignore_errors=True)
    for i in range(num_chunks):
        shutil.rmtree(base_tmp / f"{pdf_stem}_chunk_{i+1:03d}_work", ignore_errors=True)

    print(f"\n=== Complete! Searchable PDF created: {output_pdf_path} ===")


def process_folder(
    input_folder: str,
    output_folder: str,
    project_id: str,
    location: str,
    processor_id: str,
    gcs_input_uri: str,
    gcs_output_uri: str,
    dpi: int = 300,
    progress_callback=None,
):
    """Process all PDFs in a folder. Files >15 pages are auto-split into chunks."""
    input_folder = Path(input_folder)
    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)

    pdf_files = sorted(input_folder.glob("*.pdf"))
    total_files = len(pdf_files)

    if total_files == 0:
        print("No PDF files found in the input folder.")
        return

    if progress_callback:
        progress_callback('folder_start', total_files)
    print(f"Found {total_files} PDF file(s) in {input_folder}")

    failed = []
    for i, pdf_path in enumerate(pdf_files):
        file_num = i + 1
        if progress_callback:
            progress_callback('file_start', file_num, total_files, pdf_path.name)

        print(f"\n{'='*60}")
        print(f"=== File {file_num}/{total_files}: {pdf_path.name} ===")
        print(f"{'='*60}")

        output_pdf = output_folder / f"{pdf_path.stem}_searchable.pdf"
        try:
            reader = PdfReader(str(pdf_path))
            num_pages = len(reader.pages)

            if num_pages > CHUNK_SIZE:
                print(f"Large document ({num_pages} pages) → auto-splitting into chunks")
                process_large_pdf_in_chunks(
                    pdf_path=str(pdf_path),
                    project_id=project_id,
                    location=location,
                    processor_id=processor_id,
                    gcs_input_uri=gcs_input_uri,
                    gcs_output_uri=gcs_output_uri,
                    output_pdf_path=str(output_pdf),
                    dpi=dpi,
                    progress_callback=progress_callback,
                )
            else:
                print(f"Standard document ({num_pages} pages)")
                process_pdf_to_searchable(
                    pdf_path=str(pdf_path),
                    project_id=project_id,
                    location=location,
                    processor_id=processor_id,
                    gcs_input_uri=gcs_input_uri,
                    gcs_output_uri=gcs_output_uri,
                    output_pdf_path=str(output_pdf),
                    dpi=dpi,
                    progress_callback=progress_callback,
                )
            if progress_callback:
                progress_callback('file_done', file_num, total_files, pdf_path.name)

        except Exception as exc:
            print(f"ERROR processing {pdf_path.name}: {exc}")
            failed.append(pdf_path.name)
            if progress_callback:
                progress_callback('file_error', file_num, total_files, pdf_path.name, str(exc))

    if failed:
        print(f"\n=== Finished with {len(failed)} error(s) ===")
        for name in failed:
            print(f"  FAILED: {name}")
    else:
        print(f"\n=== Complete! All {total_files} files processed successfully ===")


def main():
    parser = argparse.ArgumentParser(
        description='Complete PDF OCR and searchable PDF creation pipeline'
    )
    
    # Input file arguments
    parser.add_argument('pdf_path', help='Path to the PDF file to process')
    parser.add_argument('output_pdf_path', help='Path for the output searchable PDF')
    
    # Google Cloud configuration
    parser.add_argument('--project-id', required=True, help='Google Cloud project ID')
    parser.add_argument('--location', required=True, help='Google Cloud region (e.g., "us" or "eu")')
    parser.add_argument('--processor-id', required=True, help='Document AI processor ID')
    parser.add_argument('--gcs-input-uri', required=True, help='GCS URI for input folder (e.g., "gs://bucket/input/")')
    parser.add_argument('--gcs-output-uri', required=True, help='GCS URI for output folder (e.g., "gs://bucket/output/")')
    
    # Optional arguments
    parser.add_argument('--dpi', type=int, default=300, help='Resolution for rendering PDF pages (default: 300)')
    
    # Add subcommands for individual steps
    subparsers = parser.add_subparsers(dest='command', help='Individual processing steps')
    
    # OCR-only subcommand
    ocr_parser = subparsers.add_parser('ocr-only', help='Run OCR processing only')
    ocr_parser.add_argument('pdf_path', help='Path to the PDF file to process')
    ocr_parser.add_argument('--project-id', required=True, help='Google Cloud project ID')
    ocr_parser.add_argument('--location', required=True, help='Google Cloud region (e.g., "us" or "eu")')
    ocr_parser.add_argument('--processor-id', required=True, help='Document AI processor ID')
    ocr_parser.add_argument('--gcs-input-uri', required=True, help='GCS URI for input folder (e.g., "gs://bucket/input/")')
    ocr_parser.add_argument('--gcs-output-uri', required=True, help='GCS URI for output folder (e.g., "gs://bucket/output/")')
    
    # Convert-only subcommand
    convert_parser = subparsers.add_parser('convert-only', help='Create searchable PDF from existing OCR results')
    convert_parser.add_argument('pdf_path', help='Path to the original PDF file')
    convert_parser.add_argument('docai_gcs_uri', help='GCS URI to the Document AI JSON output')
    convert_parser.add_argument('output_pdf_path', help='Path for the output searchable PDF')
    convert_parser.add_argument('--dpi', type=int, default=300, help='Resolution for rendering PDF pages (default: 300)')
    
    args = parser.parse_args()
    
    # Handle subcommands
    if args.command == 'ocr-only':
        if not os.path.exists(args.pdf_path):
            print(f"Error: PDF file not found at '{args.pdf_path}'")
            return
        
        batch_process_document_ocr(
            project_id=args.project_id,
            location=args.location,
            processor_id=args.processor_id,
            gcs_input_uri=args.gcs_input_uri,
            gcs_output_uri=args.gcs_output_uri,
            local_file_path=args.pdf_path
        )
        
    elif args.command == 'convert-only':
        if not os.path.exists(args.pdf_path):
            print(f"Error: PDF file not found at '{args.pdf_path}'")
            return
        
        create_searchable_pdf_from_shards(
            pdf_path=Path(args.pdf_path),
            docai_gcs_uri=args.docai_gcs_uri,
            output_pdf_path=Path(args.output_pdf_path),
            dpi=args.dpi
        )
        
    else:
        # Full pipeline (default)
        if not os.path.exists(args.pdf_path):
            print(f"Error: PDF file not found at '{args.pdf_path}'")
            return
        
        process_pdf_to_searchable(
            pdf_path=args.pdf_path,
            project_id=args.project_id,
            location=args.location,
            processor_id=args.processor_id,
            gcs_input_uri=args.gcs_input_uri,
            gcs_output_uri=args.gcs_output_uri,
            output_pdf_path=args.output_pdf_path,
            dpi=args.dpi
        )

if __name__ == "__main__":
    main() 