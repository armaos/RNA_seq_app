"""
Step 2: Process MD5 results and create additional output
This step reads the MD5 checksums from Step 1 and creates additional output files.
"""
import os
import logging
import json
import random
import string
from datetime import datetime

logger = logging.getLogger(__name__)


def run_step2(sample_id, md5_file_path, output_dir=None, results_s3_path=None, custom_parameters=None):
    """
    Step 2: Process MD5 results and create additional output
    
    Args:
        sample_id: Sample identifier
        md5_file_path: Path to MD5 checksums file (local or will be downloaded)
        output_dir: Directory for output files
        results_s3_path: Base S3 path for results (e.g., s3://bucket/analysis_id/results/)
        custom_parameters: Optional dictionary of custom parameters
    
    Returns:
        Dictionary with step outputs and metadata
    """
    if custom_parameters is None:
        custom_parameters = {}
    
    # Log custom parameters if provided
    if custom_parameters:
        logger.info(f"Step 2 custom parameters: {custom_parameters}")
    logger.info("=" * 60)
    logger.info("STEP 2: Processing MD5 results")
    logger.info("=" * 60)
    
    if output_dir is None:
        output_dir = f"/tmp/outputs_{sample_id}"
    
    # Create step-specific output directory
    step2_dir = os.path.join(output_dir, 'step2')
    os.makedirs(step2_dir, exist_ok=True)
    
    # Check if MD5 file exists locally, if not it should have been downloaded
    if not os.path.exists(md5_file_path):
        raise FileNotFoundError(f"MD5 file not found at {md5_file_path}. It should be downloaded from S3 first.")
    
    # Read MD5 file
    logger.info(f"Reading MD5 checksums from {md5_file_path}")
    with open(md5_file_path, 'r') as f:
        md5_content = f.read()
    
    # Extract MD5 values from the file
    r1_md5 = None
    r2_md5 = None
    for line in md5_content.split('\n'):
        if 'R1' in line and 'MD5:' in line:
            r1_md5 = line.split('MD5:')[1].strip()
        elif 'R2' in line and 'MD5:' in line:
            r2_md5 = line.split('MD5:')[1].strip()
    
    logger.info(f"Extracted R1 MD5: {r1_md5}")
    if r2_md5:
        logger.info(f"Extracted R2 MD5: {r2_md5}")
    
    # Create a random output file (as requested)
    random_content = ''.join(random.choices(string.ascii_letters + string.digits, k=1000))
    random_file = os.path.join(step2_dir, 'random_output.txt')
    with open(random_file, 'w') as f:
        f.write(f"Sample ID: {sample_id}\n")
        f.write(f"Step: 2\n")
        f.write(f"Generated: {datetime.utcnow().isoformat()}\n")
        f.write(f"R1 MD5 from Step 1: {r1_md5}\n")
        if r2_md5:
            f.write(f"R2 MD5 from Step 1: {r2_md5}\n")
        f.write(f"\n{'='*60}\n")
        f.write(f"Random Content:\n")
        f.write(f"{random_content}\n")
    
    # Create summary JSON for step 2
    summary_file = os.path.join(step2_dir, 'step2_summary.json')
    summary = {
        'sample_id': sample_id,
        'step': 2,
        'timestamp': datetime.utcnow().isoformat(),
        'r1_md5': r1_md5,
        'r2_md5': r2_md5,
        'random_content_length': len(random_content)
    }
    
    with open(summary_file, 'w') as f:
        json.dump(summary, f, indent=2)
    
    # Prepare output files list with S3 paths
    output_files = []
    if results_s3_path:
        base_s3_path = f"{results_s3_path.rstrip('/')}/checkpoints/step2/"
    else:
        base_s3_path = f"s3://placeholder/checkpoints/step2/"
    
    output_files.append({
        'local_path': random_file,
        's3_path': f"{base_s3_path}random_output.txt"
    })
    
    output_files.append({
        'local_path': summary_file,
        's3_path': f"{base_s3_path}step2_summary.json"
    })
    
    logger.info(f"Step 2 completed! Random output file created.")
    
    return {
        'step': 2,
        'status': 'completed',
        'output_files': output_files,
        'metadata': {
            'r1_md5': r1_md5,
            'r2_md5': r2_md5,
            'random_content_length': len(random_content)
        }
    }
