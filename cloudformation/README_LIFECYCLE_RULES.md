# S3 Lifecycle Rules CloudFormation Stack

This CloudFormation template adds prefix-specific lifecycle rules to the uploads S3 bucket that couldn't be included in the main infrastructure template due to CloudFormation limitations.

## What This Stack Does

Adds two lifecycle rules to the uploads bucket:

1. **DeleteOldCAbfiles**: Deletes files with prefix `cAb*` after 1825 days (60 months)
2. **KeepAbInGlacier**: Files with prefix `Ab*` transition to Standard-IA (30 days) → Glacier Instant Retrieval (180 days) and stay there indefinitely (no expiration)

## Prerequisites

- Main infrastructure stack (`ngs-platform-infrastructure`) must be created first
- You need the uploads bucket name from the main stack

## Deployment

### Option 1: Using Stack Outputs (Recommended)

```bash
# Get the uploads bucket name from main stack
BUCKET_NAME=$(aws cloudformation describe-stacks \
  --stack-name ngs-platform-infrastructure \
  --query 'Stacks[0].Outputs[?OutputKey==`UploadsBucketName`].OutputValue' \
  --output text \
  --region us-east-1)

# Create the lifecycle rules stack
aws cloudformation create-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --template-body file://s3-lifecycle-rules.yaml \
  --parameters \
    ParameterKey=ProjectName,ParameterValue=ngs-platform \
    ParameterKey=Environment,ParameterValue=prod \
    ParameterKey=UploadsBucketName,ParameterValue=$BUCKET_NAME \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1
```

### Option 2: Manual Parameter Input

```bash
aws cloudformation create-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --template-body file://s3-lifecycle-rules.yaml \
  --parameters \
    ParameterKey=ProjectName,ParameterValue=ngs-platform \
    ParameterKey=Environment,ParameterValue=prod \
    ParameterKey=UploadsBucketName,ParameterValue=ngs-platform-uploads-prod \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1
```

## Verify Deployment

Check that the lifecycle rules were added:

```bash
aws s3api get-bucket-lifecycle-configuration \
  --bucket ngs-platform-uploads-prod \
  --region us-east-1
```

You should see two rules:
- `DeleteOldCAbfiles` with prefix `cAb` and expiration after 1825 days
- `KeepAbInGlacier` with prefix `Ab` and transitions (no expiration)

## Updating Rules

To update the rules, simply update the stack:

```bash
aws cloudformation update-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --template-body file://s3-lifecycle-rules.yaml \
  --parameters \
    ParameterKey=ProjectName,ParameterValue=ngs-platform \
    ParameterKey=Environment,ParameterValue=prod \
    ParameterKey=UploadsBucketName,ParameterValue=ngs-platform-uploads-prod \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1
```

## Deleting the Stack

When you delete this stack, it will remove only the lifecycle rules it manages (`DeleteOldCAbfiles` and `KeepAbInGlacier`), leaving any other lifecycle rules intact.

```bash
aws cloudformation delete-stack \
  --stack-name ngs-platform-s3-lifecycle-rules \
  --region us-east-1
```

## How It Works

This stack uses a Lambda custom resource to:
1. Read the existing S3 bucket lifecycle configuration
2. Merge in the new prefix-specific rules
3. Preserve any existing lifecycle rules from the main infrastructure stack
4. Apply the updated configuration

The Lambda function handles:
- **Create/Update**: Adds the prefix-specific rules while preserving existing rules
- **Delete**: Removes only the rules it manages, keeping other rules intact

## Notes

- The Lambda function preserves all existing lifecycle rules except the ones it manages
- If you manually add lifecycle rules via the AWS Console, they will be preserved
- The rules are applied immediately when the stack is created/updated
- Changes take effect according to S3's lifecycle processing schedule (typically daily)
