"""
Step 1: Calculate MD5 checksums of FASTQ files
This step calculates MD5 checksums for R1 and optionally R2 FASTQ files.
"""
import os
import hashlib
import logging
import json
from datetime import datetime

logger = logging.getLogger(__name__)


def calculate_md5(file_path):
    """
    Calculate MD5 checksum of a file
    
    Args:
        file_path: Path to the file
    
    Returns:
        MD5 checksum as hexadecimal string
    """
    md5_hash = hashlib.md5()
    logger.info(f"Calculating MD5 for {file_path}...")
    
    with open(file_path, "rb") as f:
        # Read file in chunks to handle large files
        for chunk in iter(lambda: f.read(4096), b""):
            md5_hash.update(chunk)
    
    checksum = md5_hash.hexdigest()
    logger.info(f"MD5 calculated: {checksum}")
    return checksum


def run_step1(sample_id, r1_fastq, r2_fastq=None, output_dir=None, results_s3_path=None, custom_parameters=None):
    """
    Step 1: Calculate MD5 checksums of FASTQ files
    
    Args:
        sample_id: Sample identifier
        r1_fastq: Path to R1 FASTQ file
        r2_fastq: Path to R2 FASTQ file (optional)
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
        logger.info(f"Step 1 custom parameters: {custom_parameters}")
    logger.info("=" * 60)
    logger.info("STEP 1: Calculating MD5 checksums")
    logger.info("=" * 60)
    
    if output_dir is None:
        output_dir = f"/tmp/outputs_{sample_id}"
    
    # Create step-specific output directory
    step1_dir = os.path.join(output_dir, 'step1')
    os.makedirs(step1_dir, exist_ok=True)
    
    # Get file information
    r1_size = os.path.getsize(r1_fastq)
    r1_size_mb = round(r1_size / (1024 * 1024), 2)
    
    # Calculate MD5 for R1
    logger.info(f"Calculating MD5 for R1 FASTQ: {r1_fastq}")
    r1_md5 = calculate_md5(r1_fastq)
    
    # Calculate MD5 for R2 if provided
    r2_md5 = None
    r2_size_mb = 0
    if r2_fastq and os.path.exists(r2_fastq):
        r2_size = os.path.getsize(r2_fastq)
        r2_size_mb = round(r2_size / (1024 * 1024), 2)
        logger.info(f"Calculating MD5 for R2 FASTQ: {r2_fastq}")
        r2_md5 = calculate_md5(r2_fastq)
    
    # Create results file
    md5_file = os.path.join(step1_dir, 'md5_checksums.txt')
    with open(md5_file, 'w') as f:
        f.write(f"Sample ID: {sample_id}\n")
        f.write(f"Analysis Date: {datetime.utcnow().isoformat()}\n")
        f.write(f"Analysis Type: MD5 Checksum (Step 1)\n")
        f.write(f"\n{'='*60}\n")
        f.write(f"R1 FASTQ File:\n")
        f.write(f"  File: {os.path.basename(r1_fastq)}\n")
        f.write(f"  Size: {r1_size_mb} MB ({r1_size:,} bytes)\n")
        f.write(f"  MD5:  {r1_md5}\n")
        if r2_fastq and r2_md5:
            f.write(f"\nR2 FASTQ File:\n")
            f.write(f"  File: {os.path.basename(r2_fastq)}\n")
            f.write(f"  Size: {r2_size_mb} MB ({r2_size:,} bytes)\n")
            f.write(f"  MD5:  {r2_md5}\n")
    
    # Create JSON summary
    summary_file = os.path.join(step1_dir, 'md5_summary.json')
    summary = {
        'sample_id': sample_id,
        'step': 1,
        'analysis_type': 'md5_checksum',
        'timestamp': datetime.utcnow().isoformat(),
        'r1_fastq': {
            'file': os.path.basename(r1_fastq),
            'size_bytes': r1_size,
            'size_mb': r1_size_mb,
            'md5': r1_md5
        }
    }
    
    if r2_fastq and r2_md5:
        summary['r2_fastq'] = {
            'file': os.path.basename(r2_fastq),
            'size_bytes': r2_size,
            'size_mb': r2_size_mb,
            'md5': r2_md5
        }
    
    with open(summary_file, 'w') as f:
        json.dump(summary, f, indent=2)
    
    # Prepare output files list with S3 paths
    output_files = []
    
    # S3 paths for step 1 outputs
    if results_s3_path:
        base_s3_path = f"{results_s3_path.rstrip('/')}/checkpoints/step1/"
    else:
        base_s3_path = f"s3://placeholder/checkpoints/step1/"
    
    output_files.append({
        'local_path': md5_file,
        's3_path': f"{base_s3_path}md5_checksums.txt"
    })
    
    output_files.append({
        'local_path': summary_file,
        's3_path': f"{base_s3_path}md5_summary.json"
    })
    
    logger.info(f"Step 1 completed! MD5 checksums calculated.")
    logger.info(f"R1 MD5: {r1_md5}")
    if r2_md5:
        logger.info(f"R2 MD5: {r2_md5}")
    
    return {
        'step': 1,
        'status': 'completed',
        'output_files': output_files,
        'metadata': {
            'r1_md5': r1_md5,
            'r1_size_mb': r1_size_mb,
            'r2_md5': r2_md5,
            'r2_size_mb': r2_size_mb
        }
    }
