#!/bin/bash
# Script to get all Flask app configuration values from CloudFormation stacks

set -e

REGION=${REGION:-us-east-1}
INFRA_STACK=${INFRA_STACK:-ngs-platform-infrastructure}
JOB_DEF_STACK=${JOB_DEF_STACK:-ngs-platform-job-definition}

echo "Getting configuration values from CloudFormation stacks..."
echo "Region: $REGION"
echo "Infrastructure Stack: $INFRA_STACK"
echo "Job Definition Stack: $JOB_DEF_STACK"
echo ""

# Get values from infrastructure stack
echo "Fetching values from infrastructure stack..."
COGNITO_USER_POOL_ID=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`CognitoUserPoolId`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

COGNITO_CLIENT_ID=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`CognitoUserPoolClientId`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

UPLOADS_BUCKET=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`UploadsBucketName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

RESULTS_BUCKET=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`ResultsBucketName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

PROJECTS_TABLE=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`ProjectsTableName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

SAMPLES_TABLE=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`SamplesTableName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

ANALYSIS_JOBS_TABLE=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`AnalysisJobsTableName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

AUDIT_LOGS_TABLE=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`AuditLogsTableName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

BATCH_QUEUE_NAME=$(aws cloudformation describe-stacks \
  --stack-name $INFRA_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`BatchJobQueueNameOut`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

# Get values from job definition stack
echo "Fetching values from job definition stack..."
BATCH_JOB_DEFINITION=$(aws cloudformation describe-stacks \
  --stack-name $JOB_DEF_STACK \
  --query 'Stacks[0].Outputs[?OutputKey==`JobDefinitionName`].OutputValue' \
  --output text \
  --region $REGION 2>/dev/null || echo "")

# Check if values were retrieved
if [ -z "$COGNITO_USER_POOL_ID" ]; then
  echo "ERROR: Could not retrieve Cognito User Pool ID. Is the infrastructure stack created?"
  exit 1
fi

echo ""
echo "=========================================="
echo "Flask App Configuration Values"
echo "=========================================="
echo ""
echo "AWS_REGION=$REGION"
echo "UPLOADS_BUCKET=$UPLOADS_BUCKET"
echo "RESULTS_BUCKET=$RESULTS_BUCKET"
echo "PROJECTS_TABLE=$PROJECTS_TABLE"
echo "SAMPLES_TABLE=$SAMPLES_TABLE"
echo "ANALYSIS_JOBS_TABLE=$ANALYSIS_JOBS_TABLE"
echo "AUDIT_LOGS_TABLE=$AUDIT_LOGS_TABLE"
echo "COGNITO_USER_POOL_ID=$COGNITO_USER_POOL_ID"
echo "COGNITO_CLIENT_ID=$COGNITO_CLIENT_ID"
echo "BATCH_QUEUE_NAME=$BATCH_QUEUE_NAME"
echo "BATCH_JOB_DEFINITION=$BATCH_JOB_DEFINITION"
echo "SECRET_KEY=<CHANGE_THIS_TO_A_SECURE_RANDOM_STRING>"
echo ""
echo "=========================================="
echo ""

# Option to create .env file
read -p "Create .env file in flask-app/ directory? (y/n) " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
  SECRET_KEY=$(openssl rand -hex 32 2>/dev/null || echo "CHANGE_THIS_TO_A_SECURE_RANDOM_STRING")
  
  cat > flask-app/.env << EOF
AWS_REGION=$REGION
UPLOADS_BUCKET=$UPLOADS_BUCKET
RESULTS_BUCKET=$RESULTS_BUCKET
PROJECTS_TABLE=$PROJECTS_TABLE
SAMPLES_TABLE=$SAMPLES_TABLE
ANALYSIS_JOBS_TABLE=$ANALYSIS_JOBS_TABLE
AUDIT_LOGS_TABLE=$AUDIT_LOGS_TABLE
COGNITO_USER_POOL_ID=$COGNITO_USER_POOL_ID
COGNITO_CLIENT_ID=$COGNITO_CLIENT_ID
BATCH_QUEUE_NAME=$BATCH_QUEUE_NAME
BATCH_JOB_DEFINITION=$BATCH_JOB_DEFINITION
SECRET_KEY=$SECRET_KEY
EOF
  
  echo "✅ Created flask-app/.env file"
  echo "⚠️  Remember to change SECRET_KEY in production!"
else
  echo "To set environment variables manually, export them or add to your .env file:"
  echo ""
  echo "export AWS_REGION=$REGION"
  echo "export UPLOADS_BUCKET=$UPLOADS_BUCKET"
  echo "export RESULTS_BUCKET=$RESULTS_BUCKET"
  echo "export PROJECTS_TABLE=$PROJECTS_TABLE"
  echo "export SAMPLES_TABLE=$SAMPLES_TABLE"
  echo "export ANALYSIS_JOBS_TABLE=$ANALYSIS_JOBS_TABLE"
  echo "export AUDIT_LOGS_TABLE=$AUDIT_LOGS_TABLE"
  echo "export COGNITO_USER_POOL_ID=$COGNITO_USER_POOL_ID"
  echo "export COGNITO_CLIENT_ID=$COGNITO_CLIENT_ID"
  echo "export BATCH_QUEUE_NAME=$BATCH_QUEUE_NAME"
  echo "export BATCH_JOB_DEFINITION=$BATCH_JOB_DEFINITION"
  echo "export SECRET_KEY=<CHANGE_THIS>"
fi

echo ""
echo "Next steps:"
echo "1. Create initial admin user in Cognito (see Step 7.2 in SETUP.md)"
echo "2. Start Flask app: cd flask-app && python app.py"
echo "3. Login at http://localhost:5001/login with your admin credentials"
