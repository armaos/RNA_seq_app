# Configuration Reference

This document lists all configuration variables and their purposes.

## Flask Application Environment Variables

Set these in your deployment environment (EC2, ECS, Elastic Beanstalk, etc.):

### Required Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `AWS_REGION` | AWS region for all services | `us-east-1` |
| `UPLOADS_BUCKET` | S3 bucket name for uploads | `ngs-platform-uploads-prod` |
| `RESULTS_BUCKET` | S3 bucket name for results | `ngs-platform-results-prod` |
| `PROJECTS_TABLE` | DynamoDB table name for projects | `ngs-platform-projects-prod` |
| `SAMPLES_TABLE` | DynamoDB table name for samples | `ngs-platform-samples-prod` |
| `ANALYSIS_JOBS_TABLE` | DynamoDB table name for analysis jobs | `ngs-platform-analysis-jobs-prod` |
| `BATCH_QUEUE_NAME` | AWS Batch job queue name | `ngs-platform-job-queue-prod` |
| `BATCH_JOB_DEFINITION` | AWS Batch job definition name | `ngs-platform-analysis-job-def-prod` |

### Optional Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `SECRET_KEY` | Flask secret key for sessions | `dev-secret-key-change-in-production` |
| `FLASK_ENV` | Flask environment | `production` |
| `FLASK_DEBUG` | Enable debug mode | `False` |

## Analysis Pipeline Environment Variables

These are automatically set by AWS Batch when jobs are submitted:

| Variable | Description | Source |
|----------|-------------|--------|
| `SAMPLE_ID` | Sample identifier | Flask app |
| `R1_FASTQ_PATH` | S3 path to R1 FASTQ | Flask app |
| `R2_FASTQ_PATH` | S3 path to R2 FASTQ (optional) | Flask app |
| `ANALYSIS_ID` | Analysis identifier | Flask app |
| `RESULTS_S3_PATH` | S3 path for results | Flask app |
| `INPUTS_S3_PATH` | S3 path for inputs | Flask app |
| `AWS_DEFAULT_REGION` | AWS region | Batch job definition |

## CloudFormation Parameters

### infrastructure.yaml

| Parameter | Description | Default | Allowed Values |
|-----------|-------------|---------|----------------|
| `ProjectName` | Base name for all resources | `ngs-platform` | Any string |
| `Environment` | Environment name | `prod` | `dev`, `staging`, `prod` |

### batch-job-definition.yaml

| Parameter | Description | Example |
|-----------|-------------|---------|
| `ProjectName` | Base name for resources | `ngs-platform` |
| `Environment` | Environment name | `prod` |
| `ECRImageUri` | ECR image URI | `123456789012.dkr.ecr.us-east-1.amazonaws.com/ngs-analysis:latest` |
| `JobRoleArn` | IAM role ARN for Batch jobs | From infrastructure stack output |

## Getting Configuration Values

### From CloudFormation Stack Outputs

```bash
aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure \
  --query 'Stacks[0].Outputs' \
  --output table
```

### From AWS Console

1. Go to CloudFormation → Stacks
2. Select your stack
3. Click "Outputs" tab

## Example Configuration Files

### .env file (for local development)

```bash
SECRET_KEY=your-secret-key-here
AWS_REGION=us-east-1
UPLOADS_BUCKET=ngs-platform-uploads-prod
RESULTS_BUCKET=ngs-platform-results-prod
PROJECTS_TABLE=ngs-platform-projects-prod
SAMPLES_TABLE=ngs-platform-samples-prod
ANALYSIS_JOBS_TABLE=ngs-platform-analysis-jobs-prod
BATCH_QUEUE_NAME=ngs-platform-job-queue-prod
BATCH_JOB_DEFINITION=ngs-platform-analysis-job-def-prod
```

### systemd service file (for EC2)

```ini
[Unit]
Description=FASTQ Analysis Platform Flask App
After=network.target

[Service]
Type=simple
User=ec2-user
WorkingDirectory=/home/ec2-user/flask-app
Environment="AWS_REGION=us-east-1"
Environment="UPLOADS_BUCKET=ngs-platform-uploads-prod"
Environment="RESULTS_BUCKET=ngs-platform-results-prod"
Environment="PROJECTS_TABLE=ngs-platform-projects-prod"
Environment="SAMPLES_TABLE=ngs-platform-samples-prod"
Environment="ANALYSIS_JOBS_TABLE=ngs-platform-analysis-jobs-prod"
Environment="BATCH_QUEUE_NAME=ngs-platform-job-queue-prod"
Environment="BATCH_JOB_DEFINITION=ngs-platform-analysis-job-def-prod"
Environment="SECRET_KEY=your-secret-key"
ExecStart=/home/ec2-user/.local/bin/gunicorn --bind 0.0.0.0:5000 --workers 4 app:app
Restart=always

[Install]
WantedBy=multi-user.target
```

### ECS Task Definition (environment section)

```json
{
  "environment": [
    {
      "name": "AWS_REGION",
      "value": "us-east-1"
    },
    {
      "name": "UPLOADS_BUCKET",
      "value": "ngs-platform-uploads-prod"
    },
    {
      "name": "RESULTS_BUCKET",
      "value": "ngs-platform-results-prod"
    },
    {
      "name": "PROJECTS_TABLE",
      "value": "ngs-platform-projects-prod"
    },
    {
      "name": "SAMPLES_TABLE",
      "value": "ngs-platform-samples-prod"
    },
    {
      "name": "ANALYSIS_JOBS_TABLE",
      "value": "ngs-platform-analysis-jobs-prod"
    },
    {
      "name": "BATCH_QUEUE_NAME",
      "value": "ngs-platform-job-queue-prod"
    },
    {
      "name": "BATCH_JOB_DEFINITION",
      "value": "ngs-platform-analysis-job-def-prod"
    },
    {
      "name": "SECRET_KEY",
      "value": "your-secret-key"
    }
  ]
}
```

## Security Notes

1. **Never commit `.env` files** with real credentials to version control
2. **Use AWS Secrets Manager** or Parameter Store for production secrets
3. **Rotate SECRET_KEY** regularly
4. **Use IAM roles** instead of access keys when possible (EC2, ECS, Lambda)

## Validation

To verify your configuration is correct:

```bash
# Test Flask app can connect to DynamoDB
python3 -c "
import boto3
import os
dynamodb = boto3.resource('dynamodb', region_name=os.environ.get('AWS_REGION', 'us-east-1'))
table = dynamodb.Table(os.environ.get('PROJECTS_TABLE', 'ngs-platform-projects-prod'))
print('DynamoDB connection: OK')
"

# Test S3 access
python3 -c "
import boto3
import os
s3 = boto3.client('s3', region_name=os.environ.get('AWS_REGION', 'us-east-1'))
s3.list_buckets()
print('S3 connection: OK')
"

# Test Batch access
python3 -c "
import boto3
import os
batch = boto3.client('batch', region_name=os.environ.get('AWS_REGION', 'us-east-1'))
batch.describe_job_queues()
print('Batch connection: OK')
"
```

