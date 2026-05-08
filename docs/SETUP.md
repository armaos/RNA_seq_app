# Setup Guide

This guide will walk you through setting up the FASTQ Upload, Management & Analysis Platform on AWS.

## Prerequisites

- AWS Account with appropriate permissions
- AWS CLI installed and configured
- Docker installed (for building containers)
- Python 3.9+ (for local development)

## Step 1: Deploy CloudFormation Infrastructure

### 1.1 Deploy Core Infrastructure (Default VPC)


### Get Default VPC ID

```bash
aws ec2 describe-vpcs \
  --filters "Name=isDefault,Values=true" \
  --query "Vpcs[0].VpcId" \
  --output text
```

Example output: `vpc-f190428b`

### Get Default VPC Subnet IDs

```bash
# First, set your VPC ID
VPC_ID=$(aws ec2 describe-vpcs \
  --filters "Name=isDefault,Values=true" \
  --query "Vpcs[0].VpcId" \
  --output text)

# Get subnet IDs
aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=${VPC_ID}" \
  --query "Subnets[*].[SubnetId,AvailabilityZone]" \
  --output table
```

Example output: 
`
subnet-0655fafa74d31abe6  us-east-1a
subnet-348c011a  us-east-1b
subnet-6e491f24  us-east-1c
`
**Note**: You need at least 2 subnet IDs (comma-separated for CloudFormation)
Use these values in `cloudformation/parameters.json`: set `VpcId` to the `vpc-...` value and `SubnetIds` to a comma-separated list of `subnet-...` values.


```bash
cd cloudformation

aws cloudformation create-stack \
  --stack-name ngs-platform-infrastructure \
  --template-body file://infrastructure-default-vpc.yaml \
  --parameters file://parameters.json \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1
```

**Optional Parameters:**
- `MaxvCpus`: Maximum vCPUs for Batch (default: 64, adjust based on budget)
- `EnableSpotInstances`: Enable Spot instances for cost savings (default: false)


Wait for the stack to complete (this may take 10-15 minutes).


### to delete stack
```bash 
aws cloudformation delete-stack \
  --region us-east-1 \
  --stack-name ngs-platform-infrastructure

aws cloudformation wait stack-delete-complete \
  --region us-east-1 \
  --stack-name ngs-platform-infrastructure

aws cloudformation describe-stacks --stack-name ngs-platform-infrastructure --query 'Stacks[0].StackStatus' --output text 
```

### 1.2 Get Stack Outputs

```bash
aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure \
  --query 'Stacks[0].Outputs' \
  --region us-east-1
```

Save these outputs - you'll need them for configuration.

### 1.3 Deploy S3 Lifecycle Rules (Optional)

This step adds prefix-specific lifecycle rules to the uploads bucket:
- Delete files with prefix `cAb*` after 1825 days (60 months)
- Keep files with prefix `Ab*` in Glacier indefinitely

**Note**: These rules couldn't be included in the main infrastructure stack due to CloudFormation limitations, so they're deployed as a separate stack.

```bash
cd cloudformation

# Get the uploads bucket name from main stack
REGION=us-east-1
UPLOADS_BUCKET=$(aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure \
  --query 'Stacks[0].Outputs[?OutputKey==`UploadsBucketName`].OutputValue' \
  --output text \
  --region $REGION)

# Create the lifecycle rules stack
aws cloudformation create-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --template-body file://s3-lifecycle-rules.yaml \
  --parameters \
    ParameterKey=ProjectName,ParameterValue=ngs-platform \
    ParameterKey=Environment,ParameterValue=prod \
    ParameterKey=UploadsBucketName,ParameterValue=$UPLOADS_BUCKET \
  --capabilities CAPABILITY_NAMED_IAM \
  --region $REGION
```

Wait for the stack to complete (usually takes 1-2 minutes).

**To verify the lifecycle rules were added:**

```bash
aws s3api get-bucket-lifecycle-configuration \
  --bucket $UPLOADS_BUCKET \
  --region $REGION
```

**To delete the lifecycle rules stack:**

```bash
aws cloudformation delete-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --region $REGION

aws cloudformation wait stack-delete-complete \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --region $REGION
```

**Note**: Deleting this stack will remove only the lifecycle rules it manages (`DeleteOldCAbfiles` and `KeepAbInGlacier`), leaving other lifecycle rules from the main infrastructure stack intact.

## Step 2: Set Up ECR Repository

### 2.1 Create ECR Repository for Analysis Pipeline

```bash
aws ecr create-repository \
  --repository-name ngs-analysis \
  --region us-east-1
```

### 2.2 Get ECR Login

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws ecr get-login-password --region us-east-1 | \
  docker login --username AWS --password-stdin \
  ${ACCOUNT_ID}.dkr.ecr.us-east-1.amazonaws.com
```



## Step 3: Build and Push Analysis Pipeline Docker Image

Run the helper script from the repository root (it builds for `linux/amd64`, logs in to ECR, tags, and pushes):

```bash
# Reuse Docker cache (default)
bash scripts/build-and-push-analysis.sh us-east-1 ngs-analysis cache

# Force full rebuild (use after dependency/base image changes)
bash scripts/build-and-push-analysis.sh us-east-1 ngs-analysis no_cache
```

## Step 4: Deploy Batch Job Definition

### 4.1 Initial deployment (first time only)

Get the BatchJobRoleArn from Step 1.2 outputs, then:

Get this from the description of the stack of the core infrastrucutre:


```bash
cd ../cloudformation
REGION=us-east-1

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

BATCH_JOB_ROLE_ARN=$(aws cloudformation describe-stacks --stack-name ngs-platform-infrastructure --query 'Stacks[0].Outputs[?OutputKey==`BatchJobRoleArn`].OutputValue' --output text --region $REGION)

ECR_IMAGE_URI="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com/ngs-analysis:latest"

BATCH_EXECUTION_ROLE_ARN=$(aws cloudformation describe-stacks --stack-name ngs-platform-infrastructure --query 'Stacks[0].Outputs[?OutputKey==`BatchExecutionRoleArn`].OutputValue' --output text --region $REGION)
```


And now submit the stack CloudFormation for the batch Job def
```bash
aws cloudformation create-stack \
  --stack-name ngs-platform-job-definition \
  --template-body file://batch-job-definition.yaml \
  --parameters ParameterKey=ProjectName,ParameterValue=ngs-platform \
               ParameterKey=Environment,ParameterValue=prod \
               ParameterKey=ECRImageUri,ParameterValue=$ECR_IMAGE_URI \
               ParameterKey=JobRoleArn,ParameterValue=$BATCH_JOB_ROLE_ARN \
               ParameterKey=ExecutionRoleArn,ParameterValue=$BATCH_EXECUTION_ROLE_ARN \
  --capabilities CAPABILITY_NAMED_IAM \
  --region $REGION
```

### 4.2 Update existing job definition (recommended after image changes)

After the stack exists, use the helper script to update the batch job definition with the latest ECR image URI and role ARNs:

```bash
bash scripts/fix-batch-job-definition.sh
```

### to delete stack
```bash 
aws s3 rm s3://ngs-platform-results-prod --recursive 2>&1 || echo "Results bucket may not exist or is already empty"

aws cloudformation delete-stack \
  --region us-east-1 \
  --stack-name ngs-platform-job-definition

aws cloudformation wait stack-delete-complete \
  --region us-east-1 \
  --stack-name ngs-platform-job-definition
```


## Step 5: Set Up AWS Transfer Family (SFTP)

### 5.0 For manual testing without SFTP

```bash
aws s3 cp  test_data/test_sample_R1.fastq.gz s3://ngs-platform-uploads-prod/test-project-001/input/test_sample_R1.fastq.gz \
  --region us-east-1
```


### 5.1 Create SFTP Server

```bash
aws transfer create-server \
  --protocols SFTP \
  --identity-provider-type SERVICE_MANAGED \
  --endpoint-type PUBLIC \
  --region us-east-1
```

Save the ServerId from the response.

### 5.2 Create IAM Role for SFTP Users

Create a file `sftp-user-policy.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "s3:ListBucket",
        "s3:GetBucketLocation"
      ],
      "Resource": "arn:aws:s3:::ngs-platform-uploads-prod"
    },
    {
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:GetObject",
        "s3:DeleteObject"
      ],
      "Resource": "arn:aws:s3:::ngs-platform-uploads-prod/*"
    }
  ]
}
```

Create the policy:

```bash
aws iam create-policy \
  --policy-name SFTPUserPolicy \
  --policy-document file://sftp-user-policy.json
```

### 5.3 Create SFTP User

```bash
# Create IAM user
aws iam create-user --user-name sftp-lab-user

# Attach policy
aws iam attach-user-policy \
  --user-name sftp-lab-user \
  --policy-arn arn:aws:iam::<account-id>:policy/SFTPUserPolicy

# Create SFTP user
aws transfer create-user \
  --server-id <server-id-from-step-5.1> \
  --user-name sftp-lab-user \
  --role arn:aws:iam::<account-id>:role/<sftp-role> \
  --home-directory /ngs-uploads/project001/input \
  --region us-east-1
```

## Step 6: Deploy Flask Application to EC2

1. Launch an EC2 instance (Amazon Linux 2, t3.medium or larger)
2. Attach the FlaskAppRole IAM role (from infrastructure stack)
3. Install dependencies:

```bash
sudo yum update -y
sudo yum install -y python3 python3-pip git
pip3 install --user gunicorn
```

4. Clone your repository or copy files
5. Install Python dependencies:

```bash
cd flask-app
pip3 install --user -r requirements.txt
```

6. Set environment variables by running `./scripts/get-flask-config.sh` from the project root on EC2 (this creates `flask-app/.env`; optionally copy it to `/home/ec2-user/.env` for systemd `EnvironmentFile`)
7. Run with gunicorn:

```bash
gunicorn --bind 0.0.0.0:5000 --workers 4 app:app
```

## Step 7: Get Cognito Configuration and Create Initial Users

### 7.1 Get Cognito Values from Stack Outputs

```bash
REGION=us-east-1

# Get Cognito User Pool ID
COGNITO_USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure \
  --query 'Stacks[0].Outputs[?OutputKey==`CognitoUserPoolId`].OutputValue' \
  --output text \
  --region $REGION)

# Get Cognito Client ID
COGNITO_CLIENT_ID=$(aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure \
  --query 'Stacks[0].Outputs[?OutputKey==`CognitoUserPoolClientId`].OutputValue' \
  --output text \
  --region $REGION)

echo "Cognito User Pool ID: $COGNITO_USER_POOL_ID"
echo "Cognito Client ID: $COGNITO_CLIENT_ID"
```

### 7.2 Create Initial Admin User

Create your first admin user in Cognito:

```bash
# Set your admin email and temporary password
ADMIN_EMAIL=admin@example.com
TEMP_PASSWORD=TempPass123!

# Create admin user
aws cognito-idp admin-create-user \
  --user-pool-id $COGNITO_USER_POOL_ID \
  --username $ADMIN_EMAIL \
  --user-attributes \
    Name=email,Value=$ADMIN_EMAIL \
    Name=email_verified,Value=true \
    Name=custom:role,Value=admin \
  --temporary-password $TEMP_PASSWORD \
  --message-action SUPPRESS \
  --region $REGION

# Set permanent password
aws cognito-idp admin-set-user-password \
  --user-pool-id $COGNITO_USER_POOL_ID \
  --username $ADMIN_EMAIL \
  --password $TEMP_PASSWORD \
  --permanent \
  --region $REGION
```

**Note**: Because `--permanent` is used above, the user will not be forced to change their password on first login.

**Note**: After creating the initial admin user, create and manage additional users (update roles, enable/disable) from the Flask web interface once you log in as admin.

## Step 8: Configure Flask Application

Use the helper script to fetch the required values from CloudFormation and create the Flask `.env` file:

```bash
# From project root
./scripts/get-flask-config.sh
```

This script will:
- Fetch all configuration values from CloudFormation stacks
- Display them for verification
- Optionally create a `.env` file in `flask-app/` directory

## Step 9: Create Initial Project

Create the initial project from the Flask web interface:

1. Log in with your admin user
2. Open the dashboard
3. Click `Create New Project`
4. Enter the project ID and project name
5. Save the project

## Step 10: Test the System

1. Upload a FASTQ file via SFTP to `project001/input/` or manually to `s3://ngs-platform-uploads-prod/project001/input/`
2. Access the Flask web interface
3. Register a sample
4. Launch an analysis
5. Monitor job status
6. View results

## Cleanup: Delete All Resources

⚠️ **WARNING**: This will delete ALL data including S3 buckets, DynamoDB tables, and all AWS resources. Make sure you have backups!

### Delete CloudFormation Stacks

Delete stacks in reverse order of creation:

#### 1. Empty S3 Buckets First

```bash
UPLOADS_BUCKET="ngs-platform-uploads-prod"
RESULTS_BUCKET="ngs-platform-results-prod"

aws s3 rm s3://${UPLOADS_BUCKET} --recursive 2>&1 || echo "Uploads bucket may not exist or is already empty"
aws s3 rm s3://${RESULTS_BUCKET} --recursive 2>&1 || echo "Results bucket may not exist or is already empty"
```

#### 2. Delete S3 Lifecycle Rules Stack (if deployed)

```bash
REGION=us-east-1

aws cloudformation delete-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --region $REGION

aws cloudformation wait stack-delete-complete \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --region $REGION
```

#### 3. Delete Batch Job Definition Stack

```bash
aws cloudformation delete-stack \
  --stack-name ngs-platform-job-definition \
  --region us-east-1

aws cloudformation wait stack-delete-complete \
  --stack-name ngs-platform-job-definition \
  --region us-east-1
```

#### 4. Delete Main Infrastructure Stack

```bash
# Delete infrastructure stack
aws cloudformation delete-stack \
  --stack-name ngs-platform-infrastructure \
  --region us-east-1

aws cloudformation wait stack-delete-complete \
  --stack-name ngs-platform-infrastructure \
  --region us-east-1

# Verify deletion
aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure 2>&1 | grep -i "does not exist" && echo "Stack deleted successfully" || echo "Stack still exists"
```

**Note**: Stack deletion may take 10-15 minutes.

### Manual Cleanup (If Stacks Fail to Delete)

If stack deletion fails, manually clean up resources:

#### Empty and Delete S3 Buckets

```bash
UPLOADS_BUCKET="ngs-platform-uploads-prod"
RESULTS_BUCKET="ngs-platform-results-prod"

aws s3 rm s3://${UPLOADS_BUCKET} --recursive
aws s3 rm s3://${RESULTS_BUCKET} --recursive

aws s3 rb s3://${UPLOADS_BUCKET}
aws s3 rb s3://${RESULTS_BUCKET}
```

#### Delete DynamoDB Tables

```bash
aws dynamodb delete-table --table-name ngs-platform-projects-prod
aws dynamodb delete-table --table-name ngs-platform-samples-prod
aws dynamodb delete-table --table-name ngs-platform-analysis-jobs-prod
aws dynamodb delete-table --table-name ngs-platform-audit-logs-prod
```

#### Delete ECR Repositories (Optional)

```bash
aws ecr delete-repository --repository-name ngs-analysis --force
aws ecr delete-repository --repository-name ngs-flask-app --force
```

### Verify Cleanup

```bash
# Check stacks
aws cloudformation list-stacks \
  --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE DELETE_COMPLETE \
  --query 'StackSummaries[?contains(StackName, `ngs-platform`)].StackName' \
  --output table

# Check S3 buckets
aws s3 ls | grep ngs-platform

# Check DynamoDB tables
aws dynamodb list-tables | grep ngs-platform
```

All should return empty results if cleanup was successful.

## Next Steps

- Set up Application Load Balancer for Flask app
- Configure SSL/TLS certificates
- Set up CloudWatch alarms
- Customize analysis pipeline in `analysis-pipeline/analysis/analysis_workflow.py`

