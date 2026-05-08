#!/bin/bash
# Script to build and push analysis pipeline Docker image to ECR

set -e

REGION="${1:-us-east-1}"
REPO_NAME="${2:-ngs-analysis}"
BUILD_MODE="${3:-cache}" # allowed: cache | no_cache

# Get AWS account ID
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

if [ -z "$ACCOUNT_ID" ]; then
    echo "Error: Could not get AWS account ID"
    exit 1
fi

ECR_URI="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com/${REPO_NAME}"

BUILD_FLAGS="--platform linux/amd64"
case "${BUILD_MODE}" in
    cache)
        echo "Building Docker image for linux/amd64 platform (with cache)..."
        ;;
    no_cache|no-cache)
        echo "Building Docker image for linux/amd64 platform (no cache)..."
        BUILD_FLAGS="${BUILD_FLAGS} --no-cache"
        ;;
    *)
        echo "Error: invalid build mode '${BUILD_MODE}'. Use 'cache' or 'no_cache'."
        echo "Usage: $0 [region] [repo_name] [cache|no_cache]"
        exit 1
        ;;
esac

cd "$(dirname "$0")/../analysis-pipeline"
docker build ${BUILD_FLAGS} -t ${REPO_NAME}:latest .

echo "Logging in to ECR..."
aws ecr get-login-password --region ${REGION} | \
    docker login --username AWS --password-stdin ${ECR_URI}

echo "Tagging image..."
docker tag ${REPO_NAME}:latest ${ECR_URI}:latest

echo "Pushing image to ECR..."
docker push ${ECR_URI}:latest

echo "Image pushed successfully!"
echo "ECR URI: ${ECR_URI}:latest"
echo ""
echo "Use this URI when deploying the batch job definition:"
echo "${ECR_URI}:latest"
echo ""
echo "Build modes:"
echo "  cache    -> re-use Docker cache (faster, default)"
echo "  no_cache -> force full rebuild (use after dependency/base image changes)"

