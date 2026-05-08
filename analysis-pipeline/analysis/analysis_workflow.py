"""
Analysis workflow orchestrator with checkpoint support
Orchestrates individual step scripts to run the complete pipeline
"""
import os
import logging
from analysis.step1_calculate_md5 import run_step1
from analysis.step2_process_md5 import run_step2

logger = logging.getLogger(__name__)


class AnalysisWorkflow:
    """Two-step analysis workflow with checkpoint support"""
    
    def __init__(self, results_s3_path=None, custom_parameters=None):
        """
        Initialize workflow
        
        Args:
            results_s3_path: Base S3 path for results (e.g., s3://bucket/analysis_id/results/)
            custom_parameters: Optional dictionary of custom parameters to pass to steps
        """
        self.results_s3_path = results_s3_path or os.environ.get('RESULTS_S3_PATH', '')
        self.custom_parameters = custom_parameters or {}
        self.checkpoint_path = None
        if self.results_s3_path:
            # Checkpoint path: s3://bucket/analysis_id/checkpoints/checkpoint.json
            base_path = self.results_s3_path.rstrip('/')
            if '/results/' in base_path:
                base_path = base_path.split('/results/')[0]
            self.checkpoint_path = f"{base_path}/checkpoints/checkpoint.json"
    
    def step1_calculate_md5(self, sample_id, r1_fastq, r2_fastq=None, output_dir=None):
        """
        Step 1: Calculate MD5 checksums of FASTQ files
        Delegates to step1_calculate_md5.py script
        
        Args:
            sample_id: Sample identifier
            r1_fastq: Path to R1 FASTQ file
            r2_fastq: Path to R2 FASTQ file (optional)
            output_dir: Directory for output files
        
        Returns:
            Dictionary with step outputs and metadata
        """
        return run_step1(
            sample_id=sample_id,
            r1_fastq=r1_fastq,
            r2_fastq=r2_fastq,
            output_dir=output_dir,
            results_s3_path=self.results_s3_path,
            custom_parameters=self.custom_parameters
        )
    
    def step2_process_md5(self, sample_id, md5_file_path, output_dir=None):
        """
        Step 2: Process MD5 results and create additional output
        Delegates to step2_process_md5.py script
        
        Args:
            sample_id: Sample identifier
            md5_file_path: Path to MD5 checksums file (local or will be downloaded)
            output_dir: Directory for output files
        
        Returns:
            Dictionary with step outputs and metadata
        """
        return run_step2(
            sample_id=sample_id,
            md5_file_path=md5_file_path,
            output_dir=output_dir,
            results_s3_path=self.results_s3_path,
            custom_parameters=self.custom_parameters
        )
    
    def run_analysis(self, sample_id, r1_fastq, r2_fastq=None, output_dir=None, checkpoint=None):
        """
        Run complete two-step analysis workflow with checkpoint support
        
        Args:
            sample_id: Sample identifier
            r1_fastq: Path to R1 FASTQ file
            r2_fastq: Path to R2 FASTQ file (optional)
            output_dir: Directory for output files
            checkpoint: Optional checkpoint dict to resume from
        
        Returns:
            Dictionary with all results and output file paths
        """
        logger.info(f"Running two-step analysis workflow for sample {sample_id}")
        
        if output_dir is None:
            output_dir = f"/tmp/outputs_{sample_id}"
        
        os.makedirs(output_dir, exist_ok=True)
        
        all_output_files = []
        all_statistics = {}
        
        # Determine which steps to run based on checkpoint
        last_completed_step = checkpoint.get('last_completed_step', -1) if checkpoint else -1
        
        # Step 1: Calculate MD5
        if last_completed_step < 0:
            logger.info("Running Step 1: Calculate MD5 checksums")
            step1_result = self.step1_calculate_md5(
                sample_id=sample_id,
                r1_fastq=r1_fastq,
                r2_fastq=r2_fastq,
                output_dir=output_dir
            )
            all_output_files.extend(step1_result['output_files'])
            all_statistics['step1'] = step1_result['metadata']
        else:
            logger.info("Step 1 already completed (skipping)")
        
        # Step 2: Process MD5 results
        if last_completed_step < 1:
            logger.info("Running Step 2: Process MD5 results")
            
            # Get MD5 file path from step 1 output or checkpoint
            if checkpoint and 'step1' in checkpoint.get('steps', {}):
                # MD5 file should be in S3, will be downloaded by main.py
                md5_s3_path = checkpoint['steps']['step1']['outputs'][0]  # First output is md5_checksums.txt
                # Local path where it will be downloaded
                md5_local_path = os.path.join(output_dir, 'step1', 'md5_checksums.txt')
            else:
                # From step 1 result (if we just ran it)
                md5_local_path = os.path.join(output_dir, 'step1', 'md5_checksums.txt')
            
            step2_result = self.step2_process_md5(
                sample_id=sample_id,
                md5_file_path=md5_local_path,
                output_dir=output_dir
            )
            all_output_files.extend(step2_result['output_files'])
            all_statistics['step2'] = step2_result['metadata']
        else:
            logger.info("Step 2 already completed (skipping)")
        
        return {
            'output_files': all_output_files,
            'statistics': all_statistics
        }

