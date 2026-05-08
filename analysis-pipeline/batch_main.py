#!/usr/bin/env python3
"""
Batch adapter for Vectorlabs antibody pipeline.
Runs in AWS Batch: downloads FASTQs from S3, runs 4-step pipeline with checkpointing,
uploads results to S3, updates DynamoDB. Supports re-run from step N.
"""
import os
import sys
import json
import logging
import signal
import boto3
from datetime import datetime
from pathlib import Path
from botocore.exceptions import ClientError

# Ensure vectorlabs_pipeline is importable (same image /app)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vectorlabs_pipeline.config import PipelineConfig
from vectorlabs_pipeline.steps.trinity import TrinityRunner
from vectorlabs_pipeline.steps.rsem import RSEMRunner
from vectorlabs_pipeline.steps.blast_filter import BLASTFilter
from vectorlabs_pipeline.steps.id_chains import identify_chains
from vectorlabs_pipeline.steps.summarise import ChainSummariser
from vectorlabs_pipeline.io.output_writer import ChainResultWriter
from vectorlabs_pipeline.fastq_utils import find_fastq_pair

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Environment variables (same contract as original main.py)
SAMPLE_ID = os.environ.get('SAMPLE_ID')
R1_FASTQ_PATH = os.environ.get('R1_FASTQ_PATH')
R2_FASTQ_PATH = os.environ.get('R2_FASTQ_PATH')
ANALYSIS_ID = os.environ.get('ANALYSIS_ID')
RESULTS_S3_PATH = os.environ.get('RESULTS_S3_PATH')
INPUTS_S3_PATH = os.environ.get('INPUTS_S3_PATH')
JOB_ID = os.environ.get('JOB_ID')
PROJECT_ID = os.environ.get('PROJECT_ID')
SUBMITTED_AT_JOB_ID = os.environ.get('SUBMITTED_AT_JOB_ID')
ANALYSIS_JOBS_TABLE = os.environ.get('ANALYSIS_JOBS_TABLE')
SAMPLES_TABLE = os.environ.get('SAMPLES_TABLE')
START_FROM_STEP = os.environ.get('START_FROM_STEP')
ANALYSIS_PARAMETERS = os.environ.get('ANALYSIS_PARAMETERS', '{}')
ORIGINAL_ANALYSIS_ID = os.environ.get('ORIGINAL_ANALYSIS_ID')
STEP_ANALYSIS_MAP = os.environ.get('STEP_ANALYSIS_MAP', '{}')
ORIGINAL_RUN_NUMBER = os.environ.get('ORIGINAL_RUN_NUMBER')  # When re-running: run_number of job we're re-running from

TOTAL_STEPS = 4  # Trinity, RSEM, BLAST, id_chains+summarise

s3_client = boto3.client('s3')
dynamodb = boto3.resource('dynamodb')


def download_from_s3(s3_path, local_path):
    if not s3_path or not s3_path.startswith('s3://'):
        return False
    try:
        parts = s3_path[5:].split('/', 1)
        bucket, key = parts[0], parts[1] if len(parts) > 1 else ''
        logger.info(f"Downloading {s3_path} -> {local_path}")
        s3_client.download_file(bucket, key, local_path)
        return True
    except Exception as e:
        logger.error(f"Error downloading {s3_path}: {str(e)}")
        return False


def upload_to_s3(local_path, s3_path):
    if not s3_path or not s3_path.startswith('s3://'):
        return False
    try:
        parts = s3_path[5:].split('/', 1)
        bucket, key = parts[0], parts[1] if len(parts) > 1 else ''
        logger.info(f"Uploading {local_path} -> {s3_path}")
        s3_client.upload_file(local_path, bucket, key)
        return True
    except Exception as e:
        logger.error(f"Error uploading {local_path}: {str(e)}")
        return False


def upload_log_files(out_dir):
    if not RESULTS_S3_PATH:
        return []
    logs_dir = f"{RESULTS_S3_PATH.rstrip('/')}/logs/"
    candidates = [
        out_dir / "pipeline.log",
        out_dir / "trinity.progress.log",
    ]
    uploaded = []
    for log_path in candidates:
        if log_path.exists():
            s3_path = f"{logs_dir}{log_path.name}"
            if upload_to_s3(str(log_path), s3_path):
                uploaded.append(s3_path)
    return uploaded


def update_job_status(status, error_message=None, step_progress=None):
    if not all([ANALYSIS_JOBS_TABLE, PROJECT_ID, SUBMITTED_AT_JOB_ID]):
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
            Key={'project_id': PROJECT_ID, 'submitted_at_job_id': SUBMITTED_AT_JOB_ID},
            UpdateExpression=update_expr,
            ExpressionAttributeNames=expr_attr_names,
            ExpressionAttributeValues=expr_attr_values
        )
    except Exception as e:
        logger.error(f"Failed to update job status: {str(e)}")


def update_sample_status(status):
    if not all([SAMPLES_TABLE, PROJECT_ID, SAMPLE_ID]):
        return
    try:
        table = dynamodb.Table(SAMPLES_TABLE)
        table.update_item(
            Key={'project_id': PROJECT_ID, 'sample_id': SAMPLE_ID},
            UpdateExpression='SET #status = :status',
            ExpressionAttributeNames={'#status': 'status'},
            ExpressionAttributeValues={':status': status}
        )
    except Exception as e:
        logger.error(f"Failed to update sample status: {str(e)}")


def load_checkpoint(checkpoint_s3_path):
    if not checkpoint_s3_path or not checkpoint_s3_path.startswith('s3://'):
        return None
    try:
        parts = checkpoint_s3_path[5:].split('/', 1)
        bucket, key = parts[0], parts[1] if len(parts) > 1 else ''
        s3_client.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if e.response['Error']['Code'] == '404':
            return None
        raise
    local_cp = '/tmp/checkpoint.json'
    s3_client.download_file(bucket, key, local_cp)
    with open(local_cp) as f:
        return json.load(f)


def save_checkpoint(checkpoint_data, checkpoint_s3_path):
    if not checkpoint_s3_path or not checkpoint_s3_path.startswith('s3://'):
        return
    try:
        parts = checkpoint_s3_path[5:].split('/', 1)
        bucket, key = parts[0], parts[1] if len(parts) > 1 else ''
        local_cp = '/tmp/checkpoint.json'
        with open(local_cp, 'w') as f:
            json.dump(checkpoint_data, f, indent=2)
        s3_client.upload_file(local_cp, bucket, key)
    except Exception as e:
        logger.error(f"Failed to save checkpoint: {str(e)}")


def get_source_for_step(step_num, step_analysis_map, original_analysis_id, current_analysis_id, original_run_number=None):
    """Resolve source analysis/run for checkpoint retrieval.

    Supports both legacy map values:
      { "1": "analysis123" }
    and new structured values:
      { "1": { "analysis_id": "analysis123", "run_number": "10" } }
    """
    entry = None
    if step_analysis_map:
        entry = step_analysis_map.get(step_num)
        if entry is None:
            entry = step_analysis_map.get(str(step_num))

    if isinstance(entry, dict):
        analysis_id = entry.get('analysis_id') or original_analysis_id or current_analysis_id
        run_number = entry.get('run_number')
        if run_number is not None:
            run_number = str(run_number)
        return analysis_id, run_number

    if isinstance(entry, str) and entry.strip():
        return entry, str(original_run_number) if original_run_number is not None else None

    if original_analysis_id:
        return original_analysis_id, str(original_run_number) if original_run_number is not None else None
    return current_analysis_id, str(original_run_number) if original_run_number is not None else None


def construct_s3_path_for_step_output(step_num, analysis_id, results_s3_path, output_filename, sample_id=None, run_number=None):
    if not results_s3_path.startswith('s3://'):
        return f"s3://ngs-platform-results-prod/{analysis_id}/checkpoints/step{step_num}/{output_filename}"
    parts = results_s3_path.rstrip('/').split('/')
    bucket = parts[2]
    if not sample_id or not run_number:
        try:
            results_idx = parts.index('results')
            if not sample_id and results_idx + 1 < len(parts):
                sample_id = parts[results_idx + 1]
            if not run_number and results_idx + 2 < len(parts) and parts[results_idx + 2].startswith('run_'):
                run_number = parts[results_idx + 2].replace('run_', '')
        except ValueError:
            pass
    run_number = run_number or '1'
    if sample_id:
        return f"s3://{bucket}/{analysis_id}/results/{sample_id}/run_{run_number}/checkpoints/step{step_num}/{output_filename}"
    return f"s3://{bucket}/{analysis_id}/checkpoints/step{step_num}/{output_filename}"


def build_pipeline_config_from_params(params_json):
    """Build PipelineConfig from ANALYSIS_PARAMETERS JSON. Supports nested dict or flat keys."""
    def parse_int(value, default):
        try:
            # Accept 4, "4", and 4.0, always normalize to int
            return int(float(value))
        except (TypeError, ValueError):
            return default

    try:
        data = json.loads(params_json) if params_json else {}
    except json.JSONDecodeError:
        data = {}
    # If already nested (trinity: {threads: 6}, ...), use as-is
    if isinstance(data.get('trinity'), dict) or isinstance(data.get('blast'), dict):
        return PipelineConfig.from_dict(data)
    # Flat keys: trinity_threads, trinity_max_memory, blast_evalue, etc.
    nested = {
        'trinity': {
            'threads': parse_int(data.get('trinity_threads', 6), 6),
            'max_memory': data.get('trinity_max_memory', '50G'),
            'heap_space': data.get('trinity_heap_space', '60G'),
            'extra_args': data.get('trinity_extra_args', []),
        },
        'rsem': {
            'threads': parse_int(data.get('rsem_threads', 12), 12),
            'extra_args': data.get('rsem_extra_args', []),
        },
        'blast': {
            'threads': parse_int(data.get('blast_threads', 12), 12),
            'max_hits': data.get('blast_max_hits', 200),
            'evalue': data.get('blast_evalue', '1e-4'),
            'database': data.get('blast_database', ''),
            'extra_args': data.get('blast_extra_args', []),
        },
    }
    return PipelineConfig.from_dict(nested)


def get_checkpoint_path():
    base = RESULTS_S3_PATH.rstrip('/')
    return f"{base}checkpoint.json"


def step_progress_dict(completed_steps, current_step, steps_status):
    """steps_status: dict step1..step4 -> {status, completed_at?}"""
    return {
        'total_steps': TOTAL_STEPS,
        'completed_steps': completed_steps,
        'current_step': current_step,
        'steps': steps_status,
    }


def main():
    logger.info("Vectorlabs Batch Pipeline Started")
    logger.info(f"Sample: {SAMPLE_ID}, Analysis: {ANALYSIS_ID}, Results: {RESULTS_S3_PATH}")

    if not all([SAMPLE_ID, R1_FASTQ_PATH, ANALYSIS_ID, RESULTS_S3_PATH]):
        logger.error("Missing required env vars")
        sys.exit(1)

    # Recompute step file lists with current SAMPLE_ID. These may be overridden
    # below for profile-mode reruns.
    step_files = {
        1: [f"{SAMPLE_ID}_Trinity.fasta"],
        2: [f"{SAMPLE_ID}_rsem.genes.results.txt"],
        3: [f"{SAMPLE_ID}.BLSTfltd.Trinity.fasta"],
        4: [f"{SAMPLE_ID}_Results.txt", f"{SAMPLE_ID}_Chains.Summary.txt"],
    }

    try:
        step_analysis_map = json.loads(STEP_ANALYSIS_MAP) if STEP_ANALYSIS_MAP else {}
    except json.JSONDecodeError:
        step_analysis_map = {}

    config = build_pipeline_config_from_params(ANALYSIS_PARAMETERS or '{}')

    # Extra mode flags (kept separate from PipelineConfig construction).
    # - profile_mode: "none" or "profile"
    # - profile_name: profile name inside profiles.txt (default: P1)
    # - perl_compat: if true, use Perl-compatible behavior (where supported)
    try:
        raw_params = json.loads(ANALYSIS_PARAMETERS or '{}')
    except json.JSONDecodeError:
        raw_params = {}

    perl_compat = bool(raw_params.get('perl_compat', False))

    profile_mode_raw = raw_params.get('profile_mode', 'none')
    profile_name = str(raw_params.get('profile_name', 'P1')).strip() or 'P1'

    use_profile = False
    if isinstance(profile_mode_raw, bool):
        use_profile = profile_mode_raw
    else:
        profile_mode_str = str(profile_mode_raw).strip()
        profile_mode_lower = profile_mode_str.lower()
        # Canonical values:
        # - "none" -> standard 4-step mode
        # - "profile" -> profile workflow
        # Backward compatibility:
        # - "P1"/"P2"/... as mode value means "profile enabled with that profile"
        if profile_mode_lower in ('', 'none', 'off', 'false', '0'):
            use_profile = False
        elif profile_mode_lower in ('profile', 'on', 'true', '1'):
            use_profile = True
        elif profile_mode_str in {'Pt', 'P1', 'P2', 'P3', 'P4', 'PC'}:
            use_profile = True
            profile_name = profile_mode_str
        else:
            # Unknown string -> treat as enabled for backward compatibility
            use_profile = True

        if not use_profile:
            profile_name = 'P1'

    work_dir = Path(f"/tmp/analysis_{SAMPLE_ID}")
    out_dir = work_dir / "output"
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    
    # Write pipeline logs to file for S3 upload
    log_file_path = out_dir / "pipeline.log"
    file_handler = logging.FileHandler(log_file_path)
    file_handler.setFormatter(logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s'))
    logging.getLogger().addHandler(file_handler)

    # Best-effort log upload on termination (e.g., Batch AttemptDurationSeconds timeout).
    def _handle_termination(signum, frame):
        try:
            for h in logging.getLogger().handlers:
                try:
                    h.flush()
                except Exception:
                    pass
            upload_log_files(out_dir)
        except Exception:
            pass
        try:
            update_job_status('failed', error_message=f"Terminated (signal {signum})")
            update_sample_status('analysis_failed')
        except Exception:
            pass
        # Avoid falling through potentially long cleanup; exit quickly.
        raise SystemExit(1)

    signal.signal(signal.SIGTERM, _handle_termination)
    signal.signal(signal.SIGINT, _handle_termination)

    # Checkpoint and start_from_step
    checkpoint_path = get_checkpoint_path()
    checkpoint = load_checkpoint(checkpoint_path)
    start_from_step = None
    if START_FROM_STEP:
        try:
            start_from_step = int(START_FROM_STEP)
            if start_from_step < 1 or start_from_step > TOTAL_STEPS:
                start_from_step = None
        except ValueError:
            start_from_step = None

    if use_profile:
        step_files = {
            1: [
                f"{SAMPLE_ID}_R1_001.fltd.fastq.gz",
                f"{SAMPLE_ID}_R2_001.fltd.fastq.gz",
            ],
            2: [],
            3: [],
            4: [],
        }
        if start_from_step not in (None, 1, 3):
            logger.warning(
                f"Unsupported profile START_FROM_STEP={start_from_step}; falling back to 1"
            )
            start_from_step = 1

    # Download raw FASTQs only when they are actually needed for this execution.
    # Profile reruns from iterate_pipeline consume checkpointed .fltd.fastq.gz
    # files and do not need the original raw inputs downloaded again.
    download_raw_fastqs = not (use_profile and start_from_step and start_from_step > 1)
    r1_local = work_dir / f"{SAMPLE_ID}_R1_001.fastq.gz"
    r2_local = None
    if download_raw_fastqs:
        if not download_from_s3(R1_FASTQ_PATH, str(r1_local)):
            logger.error("Failed to download R1")
            sys.exit(1)
        if R2_FASTQ_PATH:
            r2_local = work_dir / f"{SAMPLE_ID}_R2_001.fastq.gz"
            if not download_from_s3(R2_FASTQ_PATH, str(r2_local)):
                logger.error("Failed to download R2")
                sys.exit(1)
    else:
        logger.info(
            "Skipping raw FASTQ download; this profile rerun will use checkpointed filtered FASTQs"
        )

    if start_from_step and start_from_step > 1:
        # Download previous step outputs from S3 into out_dir.
        for step_num in range(1, start_from_step):
            analysis_id, source_run_number = get_source_for_step(
                step_num,
                step_analysis_map,
                ORIGINAL_ANALYSIS_ID,
                ANALYSIS_ID,
                original_run_number=ORIGINAL_RUN_NUMBER
            )
            run_number_for_prev = source_run_number or (ORIGINAL_RUN_NUMBER if ORIGINAL_RUN_NUMBER else '1')
            for fname in step_files[step_num]:
                s3_path = construct_s3_path_for_step_output(
                    step_num, analysis_id, RESULTS_S3_PATH, fname,
                    sample_id=SAMPLE_ID, run_number=run_number_for_prev
                )
                local_dir = work_dir if (use_profile and step_num < 3) else out_dir
                local_path = local_dir / fname
                if not local_path.exists():
                    if not download_from_s3(s3_path, str(local_path)):
                        logger.error(f"Re-run: missing previous step output: {s3_path}")
                        raise FileNotFoundError(f"Cannot start from step {start_from_step}: step {step_num} output not found at {s3_path}")
        # last_completed is 0-indexed (step1 -> 0, step2 -> 1, ...)
        # If we start from step N, the previously completed step is N-1.
        # Therefore last_completed must be (N-1)-1 = N-2.
        last_completed = start_from_step - 2
        steps_status = {}
        for i in range(1, TOTAL_STEPS + 1):
            steps_status[f'step{i}'] = {
                'status': 'completed' if i < start_from_step else ('running' if i == start_from_step else 'pending'),
                **({'completed_at': datetime.utcnow().isoformat()} if i < start_from_step else {})
            }
        checkpoint_data = {
            'analysis_id': ANALYSIS_ID,
            'sample_id': SAMPLE_ID,
            'last_completed_step': last_completed,  # already 0-indexed
            'steps': {f'step{k}': {'status': 'completed', 'outputs': []} for k in range(1, start_from_step)}  # placeholder
        }
    else:
        last_completed = checkpoint.get('last_completed_step', -1) if checkpoint else -1
        checkpoint_data = {
            'analysis_id': ANALYSIS_ID,
            'sample_id': SAMPLE_ID,
            'last_completed_step': last_completed,
            'steps': checkpoint.get('steps', {}) if checkpoint else {}
        }
        # Only status/completed_at for DynamoDB (no 'outputs')
        def step_for_ui(s):
            d = s if isinstance(s, dict) else {}
            return {k: d[k] for k in ('status', 'completed_at') if k in d} or {'status': d.get('status', 'pending')}
        steps_status = {
            f'step{i}': step_for_ui(checkpoint_data['steps'].get(f'step{i}', {}))
            for i in range(1, TOTAL_STEPS + 1)
        }

    initial_step_progress = step_progress_dict(
        start_from_step - 1 if (start_from_step and start_from_step > 1) else 0,
        1 if not start_from_step else start_from_step,
        {f'step{i}': {'status': 'pending'} for i in range(1, TOTAL_STEPS + 1)}
    )
    if start_from_step and start_from_step > 1:
        for i in range(1, start_from_step):
            initial_step_progress['steps'][f'step{i}'] = {'status': 'completed', 'completed_at': datetime.utcnow().isoformat()}
        initial_step_progress['steps'][f'step{start_from_step}'] = {'status': 'running'}
        initial_step_progress['completed_steps'] = start_from_step - 1
        initial_step_progress['current_step'] = start_from_step

    update_job_status('running', step_progress=initial_step_progress)
    update_sample_status('analysis_running')
    left_fastq, right_fastq = find_fastq_pair(work_dir)
    sample_name = SAMPLE_ID

    trinity_fasta = out_dir / f"{sample_name}_Trinity.fasta"
    trinity_work_dir = out_dir / "trinity_out_dir"
    rsem_file_path = out_dir / f"{sample_name}_rsem.genes.results.txt"
    filtered_fasta = out_dir / f"{sample_name}.BLSTfltd.Trinity.fasta"
    results_file = out_dir / f"{sample_name}_Results.txt"
    summary_file = out_dir / f"{sample_name}_Chains.Summary.txt"

    def upload_step_outputs(step_num, file_paths):
        base = RESULTS_S3_PATH.rstrip('/')
        if not base.endswith('/'):
            base += '/'
        prefix = f"{base}checkpoints/step{step_num}/"
        uploaded = []
        for fp in file_paths:
            path = Path(fp)
            if path.exists():
                s3_path = f"{prefix}{path.name}"
                if upload_to_s3(str(path), s3_path):
                    uploaded.append(s3_path)
        return uploaded

    try:
        if use_profile:
            logger.info(f"Profiling mode enabled: profile={profile_name}, perl_compat={perl_compat}")

            from vectorlabs_pipeline.steps.profiles import (
                load_profiles, get_default_profile, get_profile_bait_sequences
            )
            from vectorlabs_pipeline.steps.filter_reads import filter_reads
            from vectorlabs_pipeline.steps.iterate import iterate_pipeline
            from vectorlabs_pipeline.steps.coalesce import coalesce_results

            # Profile flow mapped to 4 UI steps:
            # step1=filter_reads, step2=cut_fastq, step3=iterate, step4=coalesce.
            profile_start_step = start_from_step or 1
            steps_status = {
                'step1': {'status': 'completed' if profile_start_step > 1 else 'pending'},
                'step2': {'status': 'completed' if profile_start_step > 2 else 'pending'},
                'step3': {'status': 'pending'},
                'step4': {'status': 'pending'},
            }
            checkpoint_data = {
                'analysis_id': ANALYSIS_ID,
                'sample_id': SAMPLE_ID,
                'last_completed_step': profile_start_step - 2,
                'steps': {},
            }

            import shutil

            profiles = load_profiles()
            prof = profiles.get(profile_name) if profile_name else None
            if not prof:
                profile_name = get_default_profile(profiles)
                prof = profiles[profile_name]

            profile_evalue, profile_baits = get_profile_bait_sequences(prof)
            read_depth = str(prof.get('read_depth', '100000'))
            iterations = int(prof.get('iterations', 3))
            trinity_iterations_override = raw_params.get('trinity_iterations')
            if trinity_iterations_override is None:
                trinity_iterations_override = raw_params.get('profile_iterations')
            if trinity_iterations_override is not None:
                try:
                    override_val = int(trinity_iterations_override)
                    if override_val < 1:
                        raise ValueError()
                    iterations = override_val
                    logger.info(
                        "Overriding profile iterations with ANALYSIS_PARAMETERS trinity_iterations=%s",
                        override_val,
                    )
                except (TypeError, ValueError):
                    logger.warning(
                        "Ignoring invalid trinity_iterations=%r; using profile default %s",
                        trinity_iterations_override,
                        iterations,
                    )

            logger.info(f"Using profile {profile_name}: read_depth={read_depth}, iterations={iterations}")

            # Profile pipeline: filter reads -> [resample disabled] -> iterate -> coalesce
            if profile_start_step <= 1:
                logger.info("Profile step 1/4: filter_reads")
                filtered_r1, filtered_r2 = filter_reads(
                    work_dir,
                    config=config,
                    bait_sequences=profile_baits,
                    evalue_override=profile_evalue,
                )
                outs1 = upload_step_outputs(1, [filtered_r1, filtered_r2])
                completed_at = datetime.utcnow().isoformat()
                checkpoint_data['steps']['step1'] = {'status': 'completed', 'outputs': outs1, 'completed_at': completed_at}
                checkpoint_data['last_completed_step'] = 0
                save_checkpoint(checkpoint_data, checkpoint_path)
                steps_status['step1'] = {'status': 'completed', 'completed_at': completed_at}
                update_job_status(
                    'running',
                    step_progress=step_progress_dict(1, 2, {**steps_status, 'step2': {'status': 'running'}})
                )
            else:
                completed_at = datetime.utcnow().isoformat()
                checkpoint_data['steps']['step1'] = {'status': 'completed', 'outputs': [], 'completed_at': completed_at}
                steps_status['step1'] = {'status': 'completed', 'completed_at': completed_at}

            if profile_start_step <= 2:
                logger.info(
                    "Profile step 2/4: cut_fastq skipped (resampled 100k FASTQs currently disabled)"
                )
                # Intentionally skip cut_fastq() for now. Current agreed behavior is
                # to run Trinity on the full filtered .fltd.fastq.gz files. Keep the
                # step placeholder so we can re-enable resampling later without
                # reshaping the overall profile workflow or UI.
                completed_at = datetime.utcnow().isoformat()
                checkpoint_data['steps']['step2'] = {
                    'status': 'completed',
                    'outputs': [],
                    'completed_at': completed_at,
                }
                checkpoint_data['last_completed_step'] = 1
                save_checkpoint(checkpoint_data, checkpoint_path)
                steps_status['step2'] = {'status': 'completed', 'completed_at': completed_at}
                update_job_status(
                    'running',
                    step_progress=step_progress_dict(2, 3, {**steps_status, 'step3': {'status': 'running'}})
                )
            else:
                completed_at = datetime.utcnow().isoformat()
                checkpoint_data['steps']['step2'] = {'status': 'completed', 'outputs': [], 'completed_at': completed_at}
                steps_status['step2'] = {'status': 'completed', 'completed_at': completed_at}

            profile_results_dir = out_dir / f"profile_results_{profile_name}"
            profile_results_dir.mkdir(parents=True, exist_ok=True)

            logger.info("Profile step 3/4: iterate_pipeline")
            iterate_pipeline(
                directory=work_dir,
                iterations=iterations,
                output_dir=profile_results_dir,
                config=config,
                perl_compat=perl_compat,
                bait_sequences=profile_baits,
                sample_name_override=SAMPLE_ID,
            )
            step1_src = profile_results_dir / f"{SAMPLE_ID}_Trinity.fasta_1"
            step2_src = profile_results_dir / f"{SAMPLE_ID}_rsem.genes.results.txt_1"
            step3_src = profile_results_dir / f"{SAMPLE_ID}.BLSTfltd.Trinity.fasta_1"
            step4_results_src = profile_results_dir / f"{SAMPLE_ID}_Results.txt_1"
            step4_summary_src = profile_results_dir / f"{SAMPLE_ID}_Chains.Summary.txt_1"

            step1_local = out_dir / f"{SAMPLE_ID}_Trinity.fasta"
            step2_local = out_dir / f"{SAMPLE_ID}_rsem.genes.results.txt"
            step3_local = out_dir / f"{SAMPLE_ID}.BLSTfltd.Trinity.fasta"
            step4_results_local = out_dir / f"{SAMPLE_ID}_Results.txt"
            step4_summary_local = out_dir / f"{SAMPLE_ID}_Chains.Summary.txt"

            shutil.copy2(step1_src, step1_local)
            shutil.copy2(step2_src, step2_local)
            shutil.copy2(step3_src, step3_local)
            shutil.copy2(step4_results_src, step4_results_local)
            shutil.copy2(step4_summary_src, step4_summary_local)

            iterate_outputs = [
                step1_local,
                step2_local,
                step3_local,
                step4_results_local,
                step4_summary_local,
            ]
            outs3 = upload_step_outputs(3, iterate_outputs)
            completed_at = datetime.utcnow().isoformat()
            checkpoint_data['steps']['step3'] = {'status': 'completed', 'outputs': outs3, 'completed_at': completed_at}
            checkpoint_data['last_completed_step'] = 2
            save_checkpoint(checkpoint_data, checkpoint_path)
            steps_status['step3'] = {'status': 'completed', 'completed_at': completed_at}
            update_job_status(
                'running',
                step_progress=step_progress_dict(3, 4, {**steps_status, 'step4': {'status': 'running'}})
            )

            ultimate_summary_path = profile_results_dir / "UltimateSummary.txt"
            logger.info("Profile step 4/4: coalesce_results")
            coalesce_results(
                profile_results_dir,
                output=ultimate_summary_path,
                perl_compat=perl_compat,
            )
            outs4 = upload_step_outputs(4, [ultimate_summary_path])
            completed_at = datetime.utcnow().isoformat()
            checkpoint_data['steps']['step4'] = {'status': 'completed', 'outputs': outs4, 'completed_at': completed_at}
            checkpoint_data['last_completed_step'] = 3
            save_checkpoint(checkpoint_data, checkpoint_path)
            steps_status['step4'] = {'status': 'completed', 'completed_at': completed_at}

            # Upload ultimate coalesced summary to the run output root too.
            try:
                if ultimate_summary_path.exists():
                    upload_to_s3(
                        str(ultimate_summary_path),
                        f"{RESULTS_S3_PATH.rstrip('/')}/UltimateSummary.txt",
                    )
            except Exception:
                pass

            update_job_status('running', step_progress=step_progress_dict(4, None, steps_status))

            all_outputs = []
            for k in range(1, TOTAL_STEPS + 1):
                all_outputs.extend(checkpoint_data['steps'].get(f'step{k}', {}).get('outputs', []))
            if ultimate_summary_path.exists():
                all_outputs.append(f"{RESULTS_S3_PATH.rstrip('/')}/UltimateSummary.txt")

            summary = {
                'sample_id': SAMPLE_ID,
                'analysis_id': ANALYSIS_ID,
                'status': 'completed',
                'output_files': all_outputs,
                'checkpoint': checkpoint_data,
            }
            summary_path = out_dir / 'summary.json'
            with open(summary_path, 'w') as f:
                json.dump(summary, f, indent=2)
            upload_to_s3(str(summary_path), f"{RESULTS_S3_PATH.rstrip('/')}/summary.json")

            upload_log_files(out_dir)
            update_job_status('succeeded')
            update_sample_status('analysis_completed')
            logger.info("Profile pipeline completed successfully")
            return

        # Step 1: Trinity
        if last_completed < 0:
            logger.info("Step 1: Trinity")
            update_job_status('running', step_progress=step_progress_dict(0, 1, {**steps_status, 'step1': {'status': 'running'}}))
            runner = TrinityRunner(config.trinity)
            trinity_work_dir.mkdir(parents=True, exist_ok=True)
            trinity_output = runner.run(
                left_fastq,
                right_fastq,
                trinity_work_dir,
                log_file=out_dir / "trinity.progress.log"
            )
            import shutil
            shutil.copy(trinity_output, trinity_fasta)
            outs = upload_step_outputs(1, [trinity_fasta])
            checkpoint_data['last_completed_step'] = 0
            checkpoint_data['steps']['step1'] = {'status': 'completed', 'outputs': outs, 'completed_at': datetime.utcnow().isoformat()}
            save_checkpoint(checkpoint_data, checkpoint_path)
            steps_status['step1'] = {'status': 'completed', 'completed_at': checkpoint_data['steps']['step1']['completed_at']}
            update_job_status('running', step_progress=step_progress_dict(1, 2, steps_status))
            last_completed = 0

        # Step 2: RSEM
        if last_completed < 1:
            logger.info("Step 2: RSEM")
            update_job_status('running', step_progress=step_progress_dict(1, 2, {**steps_status, 'step2': {'status': 'running'}}))
            rsem_runner = RSEMRunner(config.rsem)
            rsem_file_path = rsem_runner.run(trinity_fasta, left_fastq, right_fastq, sample_name, work_dir=out_dir)
            outs = upload_step_outputs(2, [rsem_file_path])
            checkpoint_data['last_completed_step'] = 1
            checkpoint_data['steps']['step2'] = {'status': 'completed', 'outputs': outs, 'completed_at': datetime.utcnow().isoformat()}
            save_checkpoint(checkpoint_data, checkpoint_path)
            steps_status['step2'] = {'status': 'completed', 'completed_at': checkpoint_data['steps']['step2']['completed_at']}
            update_job_status('running', step_progress=step_progress_dict(2, 3, steps_status))
            last_completed = 1

        # Step 3: BLAST filter
        if last_completed < 2:
            logger.info("Step 3: BLAST filter")
            update_job_status('running', step_progress=step_progress_dict(2, 3, {**steps_status, 'step3': {'status': 'running'}}))
            blast = BLASTFilter(config=config.blast)
            filtered_fasta = Path(blast.run(trinity_fasta, sample_name, perl_compat=perl_compat))
            outs = upload_step_outputs(3, [filtered_fasta])
            checkpoint_data['last_completed_step'] = 2
            checkpoint_data['steps']['step3'] = {'status': 'completed', 'outputs': outs, 'completed_at': datetime.utcnow().isoformat()}
            save_checkpoint(checkpoint_data, checkpoint_path)
            steps_status['step3'] = {'status': 'completed', 'completed_at': checkpoint_data['steps']['step3']['completed_at']}
            update_job_status('running', step_progress=step_progress_dict(3, 4, steps_status))
            last_completed = 2

        # Step 4: id_chains + summarise
        if last_completed < 3:
            logger.info("Step 4: id_chains + summarise")
            update_job_status('running', step_progress=step_progress_dict(3, 4, {**steps_status, 'step4': {'status': 'running'}}))
            rsem_str = str(rsem_file_path) if rsem_file_path.exists() else None
            chains = identify_chains(str(filtered_fasta), rsem_str, work_dir=str(out_dir), perl_compat=perl_compat)
            with ChainResultWriter(str(results_file), sample_name) as writer:
                writer.write_idchains_header()
                writer.write_chains_idchains(chains)
            summariser = ChainSummariser()
            rows = summariser.summarise(chains, sample_name)
            summariser.write(rows, str(summary_file), work_dir=str(out_dir))
            outs = upload_step_outputs(4, [results_file, summary_file])
            checkpoint_data['last_completed_step'] = 3
            checkpoint_data['steps']['step4'] = {'status': 'completed', 'outputs': outs, 'completed_at': datetime.utcnow().isoformat()}
            save_checkpoint(checkpoint_data, checkpoint_path)
            steps_status['step4'] = {'status': 'completed', 'completed_at': checkpoint_data['steps']['step4']['completed_at']}
            update_job_status('running', step_progress=step_progress_dict(4, None, steps_status))

        # Final summary and upload to results root
        all_outputs = []
        for k in range(1, TOTAL_STEPS + 1):
            all_outputs.extend(checkpoint_data['steps'].get(f'step{k}', {}).get('outputs', []))
        summary = {'sample_id': SAMPLE_ID, 'analysis_id': ANALYSIS_ID, 'status': 'completed', 'output_files': all_outputs, 'checkpoint': checkpoint_data}
        summary_path = out_dir / 'summary.json'
        with open(summary_path, 'w') as f:
            json.dump(summary, f, indent=2)
        upload_to_s3(str(summary_path), f"{RESULTS_S3_PATH.rstrip('/')}/summary.json")

        upload_log_files(out_dir)
        update_job_status('succeeded')
        update_sample_status('analysis_completed')
        logger.info("Pipeline completed successfully")

    except Exception as e:
        logger.error(str(e), exc_info=True)
        uploaded_logs = upload_log_files(out_dir)
        error_message = str(e)
        if uploaded_logs:
            error_message = f"{error_message} | logs: {', '.join(uploaded_logs)}"
        update_job_status('failed', error_message=error_message)
        update_sample_status('analysis_failed')
        sys.exit(1)
    finally:
        import shutil
        try:
            shutil.rmtree(work_dir)
        except Exception:
            pass


if __name__ == '__main__':
    main()
