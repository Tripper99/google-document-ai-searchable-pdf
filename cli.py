import argparse
import os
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
    dpi: int = 300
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
    print("=== Starting OCR Processing ===")
    
    # Step 1: Run OCR processing
    batch_process_document_ocr(
        project_id=project_id,
        location=location,
        processor_id=processor_id,
        gcs_input_uri=gcs_input_uri,
        gcs_output_uri=gcs_output_uri,
        local_file_path=pdf_path
    )
    
    print("\n=== Starting Searchable PDF Creation ===")
    
    # Step 2: Create searchable PDF from OCR results
    create_searchable_pdf_from_shards(
        pdf_path=Path(pdf_path),
        docai_gcs_uri=gcs_output_uri,
        output_pdf_path=Path(output_pdf_path),
        dpi=dpi
    )
    
    print(f"\n=== Complete! Searchable PDF created: {output_pdf_path} ===")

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