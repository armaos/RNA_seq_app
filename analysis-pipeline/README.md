# Analysis Pipeline – Vectorlabs Antibody Pipeline

This directory contains the **Vectorlabs antibody chain identification pipeline** plus a **Batch adapter** that runs it on AWS Batch with S3 input/output and 4-step checkpointing.

## Contents

- **`batch_main.py`** – Entry point for AWS Batch. Reads env vars, downloads R1/R2 FASTQs from S3, runs the 4-step pipeline, uploads checkpoints and results to S3, updates DynamoDB.
- **`vectorlabs_pipeline/`** – Vectorlabs Python package (Trinity → RSEM → BLAST filter → id_chains + summarise).
- **`Dockerfile`** – Image with Python 3.10, conda (Trinity, RSEM, BLAST+, bowtie2, seqtk), and the pipeline code.
- **`main.py`** and **`analysis/`** – Legacy 2-step MD5 test pipeline; not used by the Docker image (see `.dockerignore`).

## Pipeline steps (4)

1. **Trinity** – De novo transcriptome assembly from R1/R2 FASTQ.
2. **RSEM** – Expression quantification.
3. **BLAST filter** – Filter Trinity contigs with antibody bait sequences.
4. **id_chains + summarise** – Identify chains and write `*_Results.txt` and `*_Chains.Summary.txt`.

Each step’s outputs are uploaded to S3 under `checkpoints/stepN/` and DynamoDB `step_progress` is updated. Re-runs can start from a given step (previous step outputs are downloaded from S3).

## Parameters (JSON)

The Batch job receives `ANALYSIS_PARAMETERS` as JSON. Supported keys (and defaults):

- `trinity_threads`, `trinity_max_memory`, `trinity_heap_space`
- `rsem_threads`
- `blast_threads`, `blast_max_hits`, `blast_evalue`

Nested form is also supported, e.g. `{"trinity": {"threads": 8}, "blast": {"evalue": "1e-5"}}`.

## Building and pushing

```bash
./scripts/build-and-push-analysis.sh [REGION] [ECR_REPO_NAME]
```

Default: `us-east-1`, `ngs-analysis`. Builds from `analysis-pipeline/` with Dockerfile CMD `python batch_main.py`.

After pushing, update the Batch job definition stack so the image URI points to the new tag (e.g. `./scripts/fix-batch-job-definition.sh` if you use it).

## Job definition

CloudFormation `batch-job-definition.yaml` uses:

- **Command:** `python /app/batch_main.py`
- **Vcpus / Memory:** Defaults 8 and 32768 MB (Trinity/RSEM are heavy).

Override via template parameters when deploying the stack.
