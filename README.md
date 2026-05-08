# FASTQ Upload, Management & Analysis Platform

A scalable AWS-based platform for managing FASTQ file uploads from external labs via SFTP or manual S3 upload, and providing an internal web interface for sample registration, analysis job management, and results visualization.

## Project Structure

```
RNA_seq_app/
├── cloudformation/          # CloudFormation templates
│   ├── infrastructure.yaml  # Core AWS infrastructure (custom VPC option)
│   ├── infrastructure-default-vpc.yaml  # Core AWS infrastructure (default VPC option)
│   ├── batch-job-definition.yaml  # Batch job definition
├── flask-app/               # Flask web application
│   ├── app.py              # Main Flask application
│   ├── requirements.txt   # Python dependencies
│   ├── Dockerfile         # Docker image for Flask app
│   ├── .env               # Environment variables for local/dev deployment
│   └── templates/         # HTML templates
│       ├── base.html
│       ├── dashboard.html
│       ├── project_detail.html
│       ├── register_sample.html
│       ├── sample_detail.html
│       ├── edit_sample.html
│       ├── launch_analysis.html
│       ├── jobs_list.html
│       └── view_results.html
├── analysis-pipeline/       # Analysis Docker container
│   ├── Dockerfile         # Docker image for analysis
│   ├── requirements.txt   # Python dependencies
│   ├── main.py            # Entry point
│   └── analysis/          # Analysis modules
│       ├── __init__.py
│       ├── fastq_processor.py
│       └── analysis_workflow.py
├── docs/                   # Documentation
│   ├── SETUP.md          # Setup and deployment guide
│   └── USER_GUIDE.md     # User guide
├── PROJECT_PROPOSAL.md    # Complete project proposal
└── README.md             # This file
```

## Quick Start

### 1. Deploy Infrastructure

Choose the infrastructure variant from `docs/SETUP.md`:
- `infrastructure.yaml` for the custom VPC option
- `infrastructure-default-vpc.yaml` for the default VPC option

Follow `docs/SETUP.md` for the canonical deployment steps.

### 2. Build and Push Analysis Container

```bash
# From repository root when analysis code has changed
bash scripts/build-and-push-analysis.sh us-east-1 ngs-analysis cache

# Force full rebuild when dependencies/base image changed
bash scripts/build-and-push-analysis.sh us-east-1 ngs-analysis no_cache
```

### 3. Deploy Batch Job Definition

See `docs/SETUP.md` for deployment of the Batch job system.

### 4. Deploy Flask Application

See `docs/SETUP.md` for deployment instructions.

## Features

- **Dataset Upload**: External labs can upload FASTQ files via AWS Transfer Family or directly to the uploads S3 bucket
- **Sample Management**: Register, edit, and delete samples via web interface
- **Analysis Jobs**: Launch and monitor analysis jobs on AWS Batch
- **Results Viewing**: View and download analysis results
- **Autoscaling**: AWS Batch automatically scales compute capacity
- **Project Organization**: Organize samples by project

## Architecture

- **Storage**: S3 buckets for uploads and results
- **Database**: DynamoDB for metadata
- **Compute**: AWS Batch for analysis execution
- **Web Interface**: Flask application
- **File Transfer**: AWS Transfer Family (SFTP) or direct S3 upload

## Documentation

- [Project Proposal](PROJECT_PROPOSAL.md) - Complete project specification
- [Setup Guide](docs/SETUP.md) - Deployment and configuration instructions
- [User Guide](docs/USER_GUIDE.md) - End-user documentation

## Customization

### Flask Application

Modify `flask-app/app.py` and templates to customize the web interface.

## Requirements

- AWS Account
- AWS CLI configured
- Docker (for building containers)
- Python 3.9+ (for local development)

## Support

For issues or questions, please contact the development team.

