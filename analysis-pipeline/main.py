#!/usr/bin/env python3
"""
Main entry point for FASTQ analysis pipeline
Runs in AWS Batch container
"""
import os
import sys
import json
import logging
import boto3
from datetime import datetime
from botocore.exceptions import ClientError
from analysis.analysis_workflow import AnalysisWorkflow

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Get environment variables
SAMPLE_ID = os.environ.get('SAMPLE_ID')
R1_FASTQ_PATH = os.environ.get('R1_FASTQ_PATH')
R2_FASTQ_PATH = os.environ.get('R2_FASTQ_PATH')  # Optional
ANALYSIS_ID = os.environ.get('ANALYSIS_ID')
RESULTS_S3_PATH = os.environ.get('RESULTS_S3_PATH')
INPUTS_S3_PATH = os.environ.get('INPUTS_S3_PATH')
JOB_ID = os.environ.get('JOB_ID')
PROJECT_ID = os.environ.get('PROJECT_ID')
SUBMITTED_AT_JOB_ID = os.environ.get('SUBMITTED_AT_JOB_ID')
ANALYSIS_JOBS_TABLE = os.environ.get('ANALYSIS_JOBS_TABLE')
SAMPLES_TABLE = os.environ.get('SAMPLES_TABLE')
START_FROM_STEP = os.environ.get('START_FROM_STEP')  # Optional: start from specific step (1 or 2)
ANALYSIS_PARAMETERS = os.environ.get('ANALYSIS_PARAMETERS', '{}')  # Optional: custom parameters as JSON
ORIGINAL_ANALYSIS_ID = os.environ.get('ORIGINAL_ANALYSIS_ID')  # Optional: original analysis ID when re-running from a step (backward compatibility)
STEP_ANALYSIS_MAP = os.environ.get('STEP_ANALYSIS_MAP', '{}')  # Optional: JSON map of {step_num: analysis_id} for finding previous step outputs

# AWS clients
s3_client = boto3.client('s3')
dynamodb = boto3.resource('dynamodb')


def download_from_s3(s3_path, local_path):
    """Download file from S3"""
    try:
        # Parse s3://bucket/key
        if s3_path.startswith('s3://'):
            parts = s3_path[5:].split('/', 1)
            bucket = parts[0]
            key = parts[1] if len(parts) > 1 else ''
        else:
            raise ValueError(f"Invalid S3 path format: {s3_path}")
        
        logger.info(f"Downloading {s3_path} to {local_path}")
        s3_client.download_file(bucket, key, local_path)
        logger.info(f"Downloaded {s3_path} successfully")
        return True
    except Exception as e:
        logger.error(f"Error downloading {s3_path}: {str(e)}")
        return False


def upload_to_s3(local_path, s3_path):
    """Upload file to S3"""
    try:
        # Parse s3://bucket/key
        if s3_path.startswith('s3://'):
            parts = s3_path[5:].split('/', 1)
            bucket = parts[0]
            key = parts[1] if len(parts) > 1 else ''
        else:
            raise ValueError(f"Invalid S3 path format: {s3_path}")
        
        logger.info(f"Uploading {local_path} to {s3_path}")
        s3_client.upload_file(local_path, bucket, key)
        logger.info(f"Uploaded {local_path} successfully")
        return True
    except Exception as e:
        logger.error(f"Error uploading {local_path}: {str(e)}")
        return False


def update_job_status(status, error_message=None, step_progress=None):
    """Update job status in DynamoDB"""
    if not all([ANALYSIS_JOBS_TABLE, PROJECT_ID, SUBMITTED_AT_JOB_ID]):
        logger.warning("Missing required environment variables for DynamoDB update, skipping status update")
        return
    
    try:
        table = dynamodb.Table(ANALYSIS_JOBS_TABLE)
        update_expr = 'SET #status = :status'
        expr_attr_values = {':status': status}
        expr_attr_names = {'#status': 'status'}
        
        if error_message:
            update_expr += ', error_message = :err'
            expr_attr_values[':err'] = error_message
        
        if step_progress:
            update_expr += ', step_progress = :step_progress'
            expr_attr_values[':step_progress'] = step_progress
        
        table.update_item(
            Key={
                'project_id': PROJECT_ID,
                'submitted_at_job_id': SUBMITTED_AT_JOB_ID
            },
            UpdateExpression=update_expr,
            ExpressionAttributeNames=expr_attr_names,
            ExpressionAttributeValues=expr_attr_values
        )
        logger.info(f"Updated job status to: {status}")
        if step_progress:
            logger.info(f"Updated step progress: {step_progress}")
    except Exception as e:
        logger.error(f"Failed to update job status in DynamoDB: {str(e)}")
        # Don't fail the job if DynamoDB update fails


def update_sample_status(status):
    """Update sample status in DynamoDB"""
    if not all([SAMPLES_TABLE, PROJECT_ID, SAMPLE_ID]):
        logger.warning("Missing required environment variables for sample status update, skipping")
        return
    
    try:
        table = dynamodb.Table(SAMPLES_TABLE)
        table.update_item(
            Key={
                'project_id': PROJECT_ID,
                'sample_id': SAMPLE_ID
            },
            UpdateExpression='SET #status = :status',
            ExpressionAttributeNames={'#status': 'status'},
            ExpressionAttributeValues={':status': status}
        )
        logger.info(f"Updated sample status to: {status}")
    except Exception as e:
        logger.error(f"Failed to update sample status in DynamoDB: {str(e)}")
        # Don't fail the job if DynamoDB update fails


def load_checkpoint(checkpoint_s3_path):
    """Load checkpoint from S3 if it exists"""
    if not checkpoint_s3_path:
        return None
    
    try:
        # Parse s3://bucket/key
        if checkpoint_s3_path.startswith('s3://'):
            parts = checkpoint_s3_path[5:].split('/', 1)
            bucket = parts[0]
            key = parts[1] if len(parts) > 1 else ''
        else:
            return None
        
        # Check if checkpoint exists
        try:
            s3_client.head_object(Bucket=bucket, Key=key)
        except ClientError as e:
            if e.response['Error']['Code'] == '404':
                logger.info("No existing checkpoint found, starting fresh")
                return None
            else:
                raise
        
        # Download checkpoint
        logger.info(f"Loading checkpoint from {checkpoint_s3_path}")
        local_checkpoint = '/tmp/checkpoint.json'
        s3_client.download_file(bucket, key, local_checkpoint)
        
        with open(local_checkpoint, 'r') as f:
            checkpoint = json.load(f)
        
        logger.info(f"Checkpoint loaded: last completed step = {checkpoint.get('last_completed_step', -1)}")
        return checkpoint
    except Exception as e:
        logger.warning(f"Failed to load checkpoint: {str(e)}, starting fresh")
        return None


def save_checkpoint(checkpoint_data, checkpoint_s3_path):
    """Save checkpoint to S3"""
    if not checkpoint_s3_path:
        logger.warning("No checkpoint path provided, skipping checkpoint save")
        return
    
    try:
        # Parse s3://bucket/key
        if checkpoint_s3_path.startswith('s3://'):
            parts = checkpoint_s3_path[5:].split('/', 1)
            bucket = parts[0]
            key = parts[1] if len(parts) > 1 else ''
        else:
            logger.warning(f"Invalid checkpoint S3 path: {checkpoint_s3_path}")
            return
        
        # Save checkpoint locally first
        local_checkpoint = '/tmp/checkpoint.json'
        with open(local_checkpoint, 'w') as f:
            json.dump(checkpoint_data, f, indent=2)
        
        # Upload to S3
        logger.info(f"Saving checkpoint to {checkpoint_s3_path}")
        s3_client.upload_file(local_checkpoint, bucket, key)
        logger.info("Checkpoint saved successfully")
    except Exception as e:
        logger.error(f"Failed to save checkpoint: {str(e)}")
        # Don't fail the job if checkpoint save fails


def get_analysis_id_for_step(step_num, step_analysis_map, original_analysis_id, current_analysis_id):
    """
    Get the analysis ID that contains outputs for a given step.
    
    Args:
        step_num: Step number (1-indexed)
        step_analysis_map: Dictionary mapping step_num -> analysis_id
        original_analysis_id: Original analysis ID (for backward compatibility)
        current_analysis_id: Current analysis ID (fallback)
    
    Returns:
        analysis_id: The analysis ID where step outputs can be found
    """
    # First, try step analysis map (most accurate)
    if step_analysis_map and step_num in step_analysis_map:
        return step_analysis_map[step_num]
    
    # Fallback to original analysis ID (backward compatibility)
    if original_analysis_id:
        return original_analysis_id
    
    # Final fallback: current analysis
    return current_analysis_id


def construct_s3_path_for_step_output(step_num, analysis_id, results_s3_path, output_filename, sample_id=None, run_number=None):
    """
    Construct S3 path for a step's output file.
    
    Args:
        step_num: Step number (1-indexed)
        analysis_id: Analysis ID where the output exists
        results_s3_path: Base results S3 path (for extracting bucket, sample_id, and run_number)
        output_filename: Name of the output file
        sample_id: Optional sample_id (if not provided, extracted from results_s3_path)
        run_number: Optional run_number (if not provided, extracted from results_s3_path or defaults to 1)
    
    Returns:
        s3_path: Full S3 path to the output file
    """
    if results_s3_path.startswith('s3://'):
        # Parse the current results path to extract bucket, sample_id, and run_number
        # Format: s3://bucket/analysis_id/results/sample_id/run_N/
        parts = results_s3_path.rstrip('/').split('/')
        bucket = parts[2]  # s3://bucket/...
        
        # Extract sample_id and run_number from current path if not provided
        if not sample_id or not run_number:
            # Find 'results' in the path
            try:
                results_idx = parts.index('results')
                if not sample_id and results_idx + 1 < len(parts):
                    sample_id = parts[results_idx + 1]
                if not run_number and results_idx + 2 < len(parts) and parts[results_idx + 2].startswith('run_'):
                    run_number = parts[results_idx + 2].replace('run_', '')
            except ValueError:
                # 'results' not found in path
                pass
        
        # Default run_number to 1 if still not found
        if not run_number:
            run_number = '1'
        
        # If we have sample_id, construct full path; otherwise use minimal path
        if sample_id:
            return f"s3://{bucket}/{analysis_id}/results/{sample_id}/run_{run_number}/checkpoints/step{step_num}/{output_filename}"
        else:
            # Fallback: minimal path (may not work for all cases)
            return f"s3://{bucket}/{analysis_id}/checkpoints/step{step_num}/{output_filename}"
    else:
        return f"s3://ngs-platform-results-prod/{analysis_id}/checkpoints/step{step_num}/{output_filename}"


def main():
    """Main analysis workflow"""
    logger.info("=" * 60)
    logger.info("FASTQ Analysis Pipeline Started")
    logger.info("=" * 60)
    logger.info(f"Sample ID: {SAMPLE_ID}")
    logger.info(f"Analysis ID: {ANALYSIS_ID}")
    logger.info(f"R1 FASTQ: {R1_FASTQ_PATH}")
    logger.info(f"R2 FASTQ: {R2_FASTQ_PATH or 'Not provided (R1 only)'}")
    logger.info(f"Results Path: {RESULTS_S3_PATH}")
    logger.info("=" * 60)
    
    # Validate required environment variables
    if not all([SAMPLE_ID, R1_FASTQ_PATH, ANALYSIS_ID, RESULTS_S3_PATH]):
        logger.error("Missing required environment variables")
        sys.exit(1)
    
    # Initialize step progress when job starts
    initial_step_progress = {
        'total_steps': 2,
        'completed_steps': 0,
        'current_step': 1,
        'steps': {
            'step1': {'status': 'pending'},
            'step2': {'status': 'pending'}
        }
    }
    
    # Update job status to 'running'
    update_job_status('running', step_progress=initial_step_progress)
    # Update sample status to 'analysis_running'
    update_sample_status('analysis_running')
    
    # Parse custom parameters FIRST (before using them)
    try:
        custom_params = json.loads(ANALYSIS_PARAMETERS) if ANALYSIS_PARAMETERS else {}
        logger.info(f"Custom parameters: {custom_params}")
    except json.JSONDecodeError:
        logger.warning(f"Invalid JSON in ANALYSIS_PARAMETERS: {ANALYSIS_PARAMETERS}")
        custom_params = {}
    
    # Parse step-to-analysis mapping (for finding previous step outputs in re-runs)
    try:
        step_analysis_map = json.loads(STEP_ANALYSIS_MAP) if STEP_ANALYSIS_MAP else {}
        if step_analysis_map:
            logger.info(f"Step analysis map: {step_analysis_map}")
    except json.JSONDecodeError:
        logger.warning(f"Invalid JSON in STEP_ANALYSIS_MAP: {STEP_ANALYSIS_MAP}")
        step_analysis_map = {}
    
    # Create local working directory
    work_dir = f"/tmp/analysis_{SAMPLE_ID}"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(f"{work_dir}/inputs", exist_ok=True)
    os.makedirs(f"{work_dir}/outputs", exist_ok=True)
    
    # Initialize workflow with S3 path for checkpointing and custom parameters
    workflow = AnalysisWorkflow(results_s3_path=RESULTS_S3_PATH, custom_parameters=custom_params)
    
    # Load existing checkpoint if resuming
    checkpoint = load_checkpoint(workflow.checkpoint_path)
    
    # Handle START_FROM_STEP: if specified, skip steps before it
    start_from_step = None
    if START_FROM_STEP:
        try:
            start_from_step = int(START_FROM_STEP)
            logger.info(f"Starting from step: {start_from_step}")
            if start_from_step < 1 or start_from_step > 2:
                logger.warning(f"Invalid START_FROM_STEP: {start_from_step}, ignoring")
                start_from_step = None
        except ValueError:
            logger.warning(f"Invalid START_FROM_STEP value: {START_FROM_STEP}, ignoring")
            start_from_step = None
    
    # Initialize checkpoint data structure
    # If START_FROM_STEP is set, mark previous steps as completed
    if start_from_step and start_from_step > 1:
        # Mark steps before start_from_step as completed
        last_completed = start_from_step - 2  # -1 means step 0 (before step 1), 0 means step 1 completed
        checkpoint_data = {
            'analysis_id': ANALYSIS_ID,
            'sample_id': SAMPLE_ID,
            'last_completed_step': last_completed,
            'steps': {}
        }
        # Mark step 1 as completed if starting from step 2
        # But first, try to load actual step 1 outputs from checkpoint if they exist
        if start_from_step == 2:
            step1_outputs = []
            if checkpoint and 'step1' in checkpoint.get('steps', {}):
                # Use actual outputs from checkpoint if available
                step1_outputs = checkpoint['steps']['step1'].get('outputs', [])
                logger.info(f"Found step 1 outputs in checkpoint: {step1_outputs}")
            elif checkpoint and 'steps' in checkpoint and 'step1' in checkpoint['steps']:
                step1_outputs = checkpoint['steps']['step1'].get('outputs', [])
                logger.info(f"Found step 1 outputs in checkpoint: {step1_outputs}")
            
            checkpoint_data['steps']['step1'] = {
                'status': 'completed',
                'outputs': step1_outputs,  # Use actual outputs if available
                'completed_at': checkpoint.get('steps', {}).get('step1', {}).get('completed_at', datetime.utcnow().isoformat()) if checkpoint else datetime.utcnow().isoformat()
            }
        logger.info(f"Starting from step {start_from_step}, marking previous steps as completed")
    else:
        checkpoint_data = {
            'analysis_id': ANALYSIS_ID,
            'sample_id': SAMPLE_ID,
            'last_completed_step': checkpoint.get('last_completed_step', -1) if checkpoint else -1,
            'steps': checkpoint.get('steps', {}) if checkpoint else {}
        }
    
    try:
        # Download FASTQ files (always needed for step 1)
        r1_local = f"{work_dir}/inputs/{SAMPLE_ID}_R1.fastq.gz"
        if not download_from_s3(R1_FASTQ_PATH, r1_local):
            logger.error("Failed to download R1 FASTQ")
            sys.exit(1)
        
        r2_local = None
        if R2_FASTQ_PATH:
            r2_local = f"{work_dir}/inputs/{SAMPLE_ID}_R2.fastq.gz"
            if not download_from_s3(R2_FASTQ_PATH, r2_local):
                logger.error("Failed to download R2 FASTQ")
                sys.exit(1)
        
        # STEP 1: Calculate MD5 checksums
        if checkpoint_data['last_completed_step'] < 0:
            logger.info("=" * 60)
            logger.info("Executing STEP 1: Calculate MD5 checksums")
            logger.info("=" * 60)
            
            # Update step progress: Step 1 is now running
            step_progress_running = {
                'total_steps': 2,
                'completed_steps': 0,
                'current_step': 1,
                'steps': {
                    'step1': {'status': 'running'},
                    'step2': {'status': 'pending'}
                }
            }
            update_job_status('running', step_progress=step_progress_running)
            
            step1_result = workflow.step1_calculate_md5(
                sample_id=SAMPLE_ID,
                r1_fastq=r1_local,
                r2_fastq=r2_local,
                output_dir=f"{work_dir}/outputs"
            )
            
            # Upload Step 1 outputs to S3 immediately
            logger.info("Uploading Step 1 results to S3...")
            for output_file in step1_result['output_files']:
                local_file = output_file['local_path']
                s3_file = output_file['s3_path']
                if not upload_to_s3(local_file, s3_file):
                    logger.error(f"Failed to upload {local_file} to S3")
                    raise Exception(f"Failed to upload Step 1 output: {local_file}")
            
            # Update checkpoint
            checkpoint_data['last_completed_step'] = 0
            checkpoint_data['steps']['step1'] = {
                'status': 'completed',
                'outputs': [f['s3_path'] for f in step1_result['output_files']],
                'completed_at': datetime.utcnow().isoformat()
            }
            
            # Save checkpoint after Step 1
            save_checkpoint(checkpoint_data, workflow.checkpoint_path)
            
            # Update step progress in DynamoDB
            step_progress = {
                'total_steps': 2,
                'completed_steps': 1,
                'current_step': 2,
                'steps': {
                    'step1': {'status': 'completed', 'completed_at': datetime.utcnow().isoformat()},
                    'step2': {'status': 'pending'}
                }
            }
            update_job_status('running', step_progress=step_progress)
            logger.info("Step 1 completed and checkpoint saved!")
        else:
            logger.info("Step 1 already completed (skipping)")
        
        # STEP 2: Process MD5 results
        if checkpoint_data['last_completed_step'] < 1:
            logger.info("=" * 60)
            logger.info("Executing STEP 2: Process MD5 results")
            logger.info("=" * 60)
            
            # Update step progress: Step 2 is now running
            step_progress_running = {
                'total_steps': 2,
                'completed_steps': 1,
                'current_step': 2,
                'steps': {
                    'step1': {'status': 'completed', 'completed_at': checkpoint_data['steps'].get('step1', {}).get('completed_at', datetime.utcnow().isoformat())},
                    'step2': {'status': 'running'}
                }
            }
            update_job_status('running', step_progress=step_progress_running)
            
            # Get MD5 file path from Step 1
            # If starting from step 2, try to get from checkpoint or construct path
            step1_outputs = checkpoint_data['steps'].get('step1', {}).get('outputs', [])
            md5_s3_path = None
            
            # First, try to get from checkpoint
            if step1_outputs:
                for output in step1_outputs:
                    if 'md5_checksums.txt' in output:
                        md5_s3_path = output
                        break
            
            # If not in checkpoint, try to load from checkpoint file
            if not md5_s3_path and checkpoint:
                step1_checkpoint = checkpoint.get('steps', {}).get('step1', {})
                if step1_checkpoint.get('outputs'):
                    for output in step1_checkpoint['outputs']:
                        if 'md5_checksums.txt' in output:
                            md5_s3_path = output
                            break
            
            # Use step-to-analysis mapping to find which analysis has step 1 outputs
            if not md5_s3_path:
                # Get analysis ID for step 1 using helper function
                analysis_id_for_step1 = get_analysis_id_for_step(
                    1, step_analysis_map, ORIGINAL_ANALYSIS_ID, ANALYSIS_ID
                )
                
                # Extract sample_id from current RESULTS_S3_PATH
                # Format: s3://bucket/analysis_id/results/sample_id/run_N/
                sample_id_for_path = SAMPLE_ID  # Use current sample_id (should be same)
                run_number_for_path = '1'  # Parent analysis typically has run_1
                
                # Construct S3 path using helper function
                md5_s3_path = construct_s3_path_for_step_output(
                    1, analysis_id_for_step1, RESULTS_S3_PATH, 'md5_checksums.txt',
                    sample_id=sample_id_for_path, run_number=run_number_for_path
                )
                logger.info(f"Looking for step 1 outputs in analysis {analysis_id_for_step1}: {md5_s3_path}")
            
            # Final fallback: construct expected path using current analysis ID
            if not md5_s3_path:
                base_path = RESULTS_S3_PATH.rstrip('/')
                if '/results/' in base_path:
                    base_path = base_path.split('/results/')[0]
                md5_s3_path = f"{base_path}/checkpoints/step1/md5_checksums.txt"
                logger.info(f"Using fallback path for step 1 outputs: {md5_s3_path}")
            
            # Download MD5 file from S3 if not present locally
            md5_local_path = f"{work_dir}/outputs/step1/md5_checksums.txt"
            os.makedirs(os.path.dirname(md5_local_path), exist_ok=True)
            
            if not os.path.exists(md5_local_path):
                logger.info(f"Downloading MD5 file from S3: {md5_s3_path}")
                if not download_from_s3(md5_s3_path, md5_local_path):
                    logger.error(f"Failed to download MD5 file from {md5_s3_path}")
                    # If starting from step 2 but step 1 outputs don't exist, we need to run step 1 first
                    if start_from_step == 2:
                        logger.error("Cannot start from step 2: Step 1 outputs not found. Step 1 must be completed first.")
                        raise Exception("Cannot start from step 2: Step 1 outputs (MD5 file) not found in S3. Please run step 1 first or ensure step 1 completed successfully.")
                    else:
                        raise Exception(f"Failed to download Step 1 output for Step 2")
            else:
                logger.info(f"MD5 file already exists locally: {md5_local_path}")
            
            # Run Step 2
            step2_result = workflow.step2_process_md5(
                sample_id=SAMPLE_ID,
                md5_file_path=md5_local_path,
                output_dir=f"{work_dir}/outputs"
            )
            
            # Upload Step 2 outputs to S3 immediately
            logger.info("Uploading Step 2 results to S3...")
            for output_file in step2_result['output_files']:
                local_file = output_file['local_path']
                s3_file = output_file['s3_path']
                if not upload_to_s3(local_file, s3_file):
                    logger.error(f"Failed to upload {local_file} to S3")
                    raise Exception(f"Failed to upload Step 2 output: {local_file}")
            
            # Update checkpoint
            checkpoint_data['last_completed_step'] = 1
            checkpoint_data['steps']['step2'] = {
                'status': 'completed',
                'outputs': [f['s3_path'] for f in step2_result['output_files']],
                'completed_at': datetime.utcnow().isoformat()
            }
            
            # Save checkpoint after Step 2
            save_checkpoint(checkpoint_data, workflow.checkpoint_path)
            
            # Update step progress in DynamoDB
            step_progress = {
                'total_steps': 2,
                'completed_steps': 2,
                'current_step': None,
                'steps': {
                    'step1': {'status': 'completed', 'completed_at': checkpoint_data['steps']['step1'].get('completed_at', datetime.utcnow().isoformat())},
                    'step2': {'status': 'completed', 'completed_at': datetime.utcnow().isoformat()}
                }
            }
            update_job_status('running', step_progress=step_progress)
            logger.info("Step 2 completed and checkpoint saved!")
        else:
            logger.info("Step 2 already completed (skipping)")
        
        # Collect all output files for final summary
        all_output_files = []
        for step_name, step_info in checkpoint_data['steps'].items():
            all_output_files.extend(step_info.get('outputs', []))
        
        # Create final summary JSON
        summary = {
            'sample_id': SAMPLE_ID,
            'analysis_id': ANALYSIS_ID,
            'status': 'completed',
            'output_files': all_output_files,
            'checkpoint': checkpoint_data
        }
        
        summary_path = f"{work_dir}/outputs/summary.json"
        with open(summary_path, 'w') as f:
            json.dump(summary, f, indent=2)
        
        # Upload final summary
        summary_s3 = f"{RESULTS_S3_PATH}summary.json"
        upload_to_s3(summary_path, summary_s3)
        
        # Update job status to 'succeeded'
        update_job_status('succeeded')
        # Update sample status to 'analysis_completed'
        update_sample_status('analysis_completed')
        
        logger.info("=" * 60)
        logger.info("Analysis completed successfully!")
        logger.info(f"Completed {len(checkpoint_data['steps'])} steps")
        logger.info("=" * 60)
        
    except Exception as e:
        error_msg = str(e)
        logger.error(f"Analysis failed: {error_msg}", exc_info=True)
        
        # Update job status to 'failed'
        update_job_status('failed', error_message=error_msg)
        # Update sample status to 'analysis_failed'
        update_sample_status('analysis_failed')
        
        sys.exit(1)
    
    finally:
        # Cleanup (optional - container will be destroyed anyway)
        import shutil
        try:
            shutil.rmtree(work_dir)
        except:
            pass


if __name__ == '__main__':
    main()

