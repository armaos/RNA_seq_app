#!/bin/bash
# Deploy or update infrastructure stack using default VPC.
# Run with: bash scripts/deploy-infrastructure.sh
set -e

REGION="${AWS_REGION:-us-east-1}"
STACK_NAME="ngs-platform-infrastructure"
TEMPLATE="infrastructure-default-vpc.yaml"
BATCH_ROOT_VOLUME_SIZE_GB="${BATCH_ROOT_VOLUME_SIZE_GB:-300}"

cd "$(dirname "$0")/../cloudformation"

echo "Getting default VPC..."
DEFAULT_VPC=$(aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" --query "Vpcs[0].VpcId" --output text --region "$REGION")
echo "Default VPC: $DEFAULT_VPC"

echo "Getting subnets (first 2)..."
SUBNETS=$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$DEFAULT_VPC" --query "Subnets[0:2].SubnetId" --output text --region "$REGION")
echo "Subnets: $SUBNETS"

# Build comma-separated subnet list for CloudFormation List<> parameter
SUBNET_LIST=$(echo $SUBNETS | tr '\t' ',' | tr ' ' ',')
echo "Subnet list: $SUBNET_LIST"

# Write JSON parameters file (required format for file://)
PARAMS_FILE="/tmp/cfn-params.json"
cat > "$PARAMS_FILE" << ENDPARAMS
[
  {"ParameterKey": "ProjectName", "ParameterValue": "ngs-platform"},
  {"ParameterKey": "Environment", "ParameterValue": "prod"},
  {"ParameterKey": "DefaultVPCId", "ParameterValue": "$DEFAULT_VPC"},
  {"ParameterKey": "DefaultSubnetIds", "ParameterValue": "$SUBNET_LIST"},
  {"ParameterKey": "BatchRootVolumeSizeGB", "ParameterValue": "$BATCH_ROOT_VOLUME_SIZE_GB"}
]
ENDPARAMS

echo ""
echo "Parameters file:"
cat "$PARAMS_FILE"
echo ""

echo "Checking stack existence: $STACK_NAME"
if aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" >/dev/null 2>&1; then
    echo "Stack exists. Updating stack: $STACK_NAME"
    set +e
    UPDATE_OUTPUT=$(aws cloudformation update-stack \
        --stack-name "$STACK_NAME" \
        --template-body "file://$TEMPLATE" \
        --parameters "file://$PARAMS_FILE" \
        --capabilities CAPABILITY_NAMED_IAM \
        --region "$REGION" 2>&1)
    UPDATE_EXIT_CODE=$?
    set -e

    if [ $UPDATE_EXIT_CODE -ne 0 ]; then
        if echo "$UPDATE_OUTPUT" | grep -q "No updates are to be performed"; then
            echo "No infrastructure changes to apply."
        else
            echo "$UPDATE_OUTPUT"
            exit $UPDATE_EXIT_CODE
        fi
    else
        echo ""
        echo "Stack update initiated. Waiting for completion..."
        aws cloudformation wait stack-update-complete --stack-name "$STACK_NAME" --region "$REGION"
    fi
else
    echo "Stack not found. Creating stack: $STACK_NAME"
    aws cloudformation create-stack \
        --stack-name "$STACK_NAME" \
        --template-body "file://$TEMPLATE" \
        --parameters "file://$PARAMS_FILE" \
        --capabilities CAPABILITY_NAMED_IAM \
        --region "$REGION"

    echo ""
    echo "Stack creation initiated. Waiting for completion..."
    aws cloudformation wait stack-create-complete --stack-name "$STACK_NAME" --region "$REGION"
fi

echo ""
echo "Stack created. Outputs:"
aws cloudformation describe-stacks --stack-name "$STACK_NAME" \
    --query 'Stacks[0].Outputs[*].[OutputKey,OutputValue]' \
    --output table --region "$REGION"
