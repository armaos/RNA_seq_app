#!/bin/bash
# Script to fix the Batch job definition with correct ECR image URI

set -e

REGION=${AWS_REGION:-us-east-1}
STACK_NAME="ngs-platform-job-definition"
INFRA_STACK_NAME="ngs-platform-infrastructure"

echo "Fixing Batch Job Definition..."
echo "================================"
echo ""

# Get AWS Account ID
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
echo "Account ID: $ACCOUNT_ID"

# Get role ARNs from infrastructure stack
echo "Fetching role ARNs from infrastructure stack..."
BATCH_JOB_ROLE_ARN=$(aws cloudformation describe-stacks \
    --stack-name "$INFRA_STACK_NAME" \
    --query 'Stacks[0].Outputs[?OutputKey==`BatchJobRoleArn`].OutputValue' \
    --output text \
    --region "$REGION")

BATCH_EXECUTION_ROLE_ARN=$(aws cloudformation describe-stacks \
    --stack-name "$INFRA_STACK_NAME" \
    --query 'Stacks[0].Outputs[?OutputKey==`BatchExecutionRoleArn`].OutputValue' \
    --output text \
    --region "$REGION")

# Construct correct ECR image URI
ECR_IMAGE_URI="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com/ngs-analysis:latest"

echo "ECR Image URI: $ECR_IMAGE_URI"
echo "Job Role ARN: $BATCH_JOB_ROLE_ARN"
echo "Execution Role ARN: $BATCH_EXECUTION_ROLE_ARN"
echo ""

# Update CloudFormation stack
echo "Updating CloudFormation stack: $STACK_NAME"
cd "$(dirname "$0")/../cloudformation"

aws cloudformation update-stack \
    --stack-name "$STACK_NAME" \
    --template-body file://batch-job-definition.yaml \
    --parameters \
        ParameterKey=ProjectName,ParameterValue=ngs-platform \
        ParameterKey=Environment,ParameterValue=prod \
        ParameterKey=ECRImageUri,ParameterValue="$ECR_IMAGE_URI" \
        ParameterKey=JobRoleArn,ParameterValue="$BATCH_JOB_ROLE_ARN" \
        ParameterKey=ExecutionRoleArn,ParameterValue="$BATCH_EXECUTION_ROLE_ARN" \
    --capabilities CAPABILITY_NAMED_IAM \
    --region "$REGION"

echo ""
echo "Stack update initiated. Waiting for completion..."
aws cloudformation wait stack-update-complete \
    --stack-name "$STACK_NAME" \
    --region "$REGION"

echo ""
echo "✅ Stack update complete!"
echo ""
echo "Verifying job definition..."
aws batch describe-job-definitions \
    --job-definition-name ngs-platform-analysis-job-def-prod \
    --status ACTIVE \
    --region "$REGION" \
    --query 'jobDefinitions[0].[revision, containerProperties.image]' \
    --output table

aws batch describe-job-definitions \
  --job-definition-name ngs-platform-analysis-job-def-small-prod \
  --status ACTIVE \
  --region "$REGION" \
  --query 'jobDefinitions[0].[revision, containerProperties.image]' \
  --output table  

aws batch describe-job-definitions \
  --job-definition-name ngs-platform-analysis-job-def-high-prod \
  --status ACTIVE \
  --region "$REGION" \
  --query 'jobDefinitions[0].[revision, containerProperties.image]' \
  --output table  

echo ""
echo "✅ Job definition updated successfully!"
echo "You can now retry your analysis job."
