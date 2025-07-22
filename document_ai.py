import os
import io
import time
import argparse
from google.cloud import documentai_v1beta3 as documentai
from google.api_core.client_options import ClientOptions
from google.cloud import storage

def batch_process_document_ocr(
    project_id: str,
    location: str,
    processor_id: str,
    gcs_input_uri: str, # GCS URI of the input PDF (e.g., "gs://your-bucket/input-folder/")
    gcs_output_uri: str, # GCS URI for output results (e.g., "gs://your-bucket/output-folder/")
    local_file_path: str, # Path to your local PDF file
) -> None:
    """
    Performs OCR on a local PDF file using Google Cloud Document AI's asynchronous
    batch processing. The local file is first uploaded to GCS.

    Args:
        project_id (str): Your Google Cloud project ID.
        location (str): The Google Cloud region where your processor is located (e.g., "us" or "eu").
        processor_id (str): The ID of your Document OCR processor.
        gcs_input_uri (str): The GCS URI for the input documents. This should be a folder.
        gcs_output_uri (str): The GCS URI where the results will be written. This should be a folder.
        local_file_path (str): The path to your local PDF file.
    """

    # Set up client options for the specified region.
    if location == "us":
        opts = ClientOptions(api_endpoint=f"{location}-documentai.googleapis.com")
    else:
        opts = ClientOptions(api_endpoint=f"{location}-documentai.googleapis.com")

    docai_client = documentai.DocumentProcessorServiceClient(client_options=opts)
    storage_client = storage.Client(project=project_id)

    # The full resource name of the processor
    resource_name = docai_client.processor_path(project_id, location, processor_id)

    # --- Step 1: Upload local file to GCS for processing ---
    # Determine bucket name and blob name from GCS input URI
    input_bucket_name = gcs_input_uri.split("gs://")[1].split("/")[0]
    input_blob_prefix = "/".join(gcs_input_uri.split("gs://")[1].split("/")[1:])
    
    # Ensure blob prefix ends with '/' if it's a folder, or adjust if it's a specific file
    if input_blob_prefix and not input_blob_prefix.endswith('/'):
        input_blob_prefix += '/'

    # Get the file name from the local path
    file_name = os.path.basename(local_file_path)
    gcs_input_blob_name = f"{input_blob_prefix}{file_name}"
    gcs_input_full_uri = f"gs://{input_bucket_name}/{gcs_input_blob_name}"

    print(f"Uploading '{local_file_path}' to '{gcs_input_full_uri}'...")
    try:
        bucket = storage_client.bucket(input_bucket_name)
        blob = bucket.blob(gcs_input_blob_name)
        blob.upload_from_filename(local_file_path)
        print("Upload complete.")
    except Exception as e:
        print(f"Error uploading file to GCS: {e}")
        return

    # --- Step 2: Configure the batch process request ---
    # Input configuration for the GCS file
    input_config = documentai.BatchDocumentsInputConfig(
        gcs_prefix=documentai.GcsPrefix(gcs_uri_prefix=gcs_input_uri)
    )

    output_config = documentai.DocumentOutputConfig(
        gcs_output_config={"gcs_uri": gcs_output_uri}
    )

    # Create the batch process request
    request = documentai.BatchProcessRequest(
        name=resource_name,
        input_documents=input_config,
        document_output_config=output_config,
    )

    print(f"\nStarting batch processing for {gcs_input_full_uri}...")
    try:
        # Start the long-running operation
        operation = docai_client.batch_process_documents(request=request)

        # --- Step 3: Wait for the operation to complete ---
        print(f"Operation started: {operation.operation.name}")
        print("Waiting for operation to complete (this may take a while for large documents)...")

        # You can use operation.result() to block until complete,
        # or poll with a loop for progress updates.
        # For simplicity, we'll block here. For a real app, you might poll.
        operation.result() # This will block until the operation is done or fails.

        print("Batch processing complete.")

        # --- Step 4: Download and process results from GCS output ---
        output_bucket_name = gcs_output_uri.split("gs://")[1].split("/")[0]
        output_prefix = "/".join(gcs_output_uri.split("gs://")[1].split("/")[1:])

    except Exception as e:
        print(f"An error occurred during batch processing: {e}")

if __name__ == "__main__":
    # Set up argument parser
    parser = argparse.ArgumentParser(description='Process a PDF file using Google Cloud Document AI OCR')
    parser.add_argument('pdf_path', help='Path to the PDF file to process')
    parser.add_argument('--project-id', required=True, help='Google Cloud project ID')
    parser.add_argument('--location', required=True, help='Google Cloud region (e.g., "us" or "eu")')
    parser.add_argument('--processor-id', required=True, help='Document AI processor ID')
    parser.add_argument('--gcs-input-uri', required=True, help='GCS URI for input folder (e.g., "gs://bucket/input/")')
    parser.add_argument('--gcs-output-uri', required=True, help='GCS URI for output folder (e.g., "gs://bucket/output/")')
    
    args = parser.parse_args()

    # --- Run the batch processing ---
    if not os.path.exists(args.pdf_path):
        print(f"Error: PDF file not found at '{args.pdf_path}'")
        print("Please provide a valid path to a PDF file.")
    else:
        batch_process_document_ocr(
            args.project_id,
            args.location,
            args.processor_id,
            args.gcs_input_uri,
            args.gcs_output_uri,
            args.pdf_path
        )
