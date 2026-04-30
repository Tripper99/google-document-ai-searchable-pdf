import argparse
import os
import tempfile
from pathlib import Path
from document_ai import batch_process_document_ocr
from overlay import create_searchable_pdf_from_shards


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

    create_searchable_pdf_from_shards(
        pdf_path=Path(pdf_path),
        docai_gcs_uri=doc_gcs_output,
        output_pdf_path=Path(output_pdf_path),
        dpi=dpi,
        progress_callback=progress_callback,
        work_dir=work_dir,
    )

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
    """Process all PDFs in a folder."""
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

    parser.add_argument('pdf_path', help='Path to the PDF file to process')
    parser.add_argument('output_pdf_path', help='Path for the output searchable PDF')

    parser.add_argument('--project-id', required=True, help='Google Cloud project ID')
    parser.add_argument('--location', required=True, help='Google Cloud region (e.g., "us" or "eu")')
    parser.add_argument('--processor-id', required=True, help='Document AI processor ID')
    parser.add_argument('--gcs-input-uri', required=True, help='GCS URI for input folder')
    parser.add_argument('--gcs-output-uri', required=True, help='GCS URI for output folder')
    parser.add_argument('--dpi', type=int, default=300, help='Resolution for rendering PDF pages (default: 300)')

    subparsers = parser.add_subparsers(dest='command', help='Individual processing steps')

    ocr_parser = subparsers.add_parser('ocr-only', help='Run OCR processing only')
    ocr_parser.add_argument('pdf_path', help='Path to the PDF file to process')
    ocr_parser.add_argument('--project-id', required=True)
    ocr_parser.add_argument('--location', required=True)
    ocr_parser.add_argument('--processor-id', required=True)
    ocr_parser.add_argument('--gcs-input-uri', required=True)
    ocr_parser.add_argument('--gcs-output-uri', required=True)

    convert_parser = subparsers.add_parser('convert-only', help='Create searchable PDF from existing OCR results')
    convert_parser.add_argument('pdf_path', help='Path to the original PDF file')
    convert_parser.add_argument('docai_gcs_uri', help='GCS URI to the Document AI JSON output')
    convert_parser.add_argument('output_pdf_path', help='Path for the output searchable PDF')
    convert_parser.add_argument('--dpi', type=int, default=300)

    args = parser.parse_args()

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
            local_file_path=args.pdf_path,
        )

    elif args.command == 'convert-only':
        if not os.path.exists(args.pdf_path):
            print(f"Error: PDF file not found at '{args.pdf_path}'")
            return
        create_searchable_pdf_from_shards(
            pdf_path=Path(args.pdf_path),
            docai_gcs_uri=args.docai_gcs_uri,
            output_pdf_path=Path(args.output_pdf_path),
            dpi=args.dpi,
        )

    else:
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
            dpi=args.dpi,
        )


if __name__ == "__main__":
    main()
