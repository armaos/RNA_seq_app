#!/bin/bash
# Script to check AWS Batch job status and CloudWatch logs

set -e

if [ -z "$1" ]; then
    echo "Usage: $0 <batch_job_id>"
    echo "Example: $0 abc123def-4567-8901-2345-678901234567"
    exit 1
fi

BATCH_JOB_ID=$1
REGION=${AWS_REGION:-us-east-1}
LOG_GROUP="/ngs-platform/batch/prod"

echo "Checking Batch Job: $BATCH_JOB_ID"
echo "=================================="
echo ""

# Get job details
echo "Job Details:"
aws batch describe-jobs --jobs "$BATCH_JOB_ID" --region "$REGION" --query 'jobs[0].{Status:status,StatusReason:statusReason,StartedAt:startedAt,StoppedAt:stoppedAt,Container:container}' --output json | jq '.'

echo ""
echo "=================================="
echo ""

# Get job status
STATUS=$(aws batch describe-jobs --jobs "$BATCH_JOB_ID" --region "$REGION" --query 'jobs[0].status' --output text)
echo "Status: $STATUS"

if [ "$STATUS" = "FAILED" ]; then
    echo ""
    echo "Job failed! Checking logs..."
    echo ""
    
    # Get log stream name
    LOG_STREAM=$(aws logs describe-log-streams \
        --log-group-name "$LOG_GROUP" \
        --log-stream-name-prefix "batch/$BATCH_JOB_ID" \
        --region "$REGION" \
        --query 'logStreams[0].logStreamName' \
        --output text 2>/dev/null || echo "")
    
    if [ -n "$LOG_STREAM" ] && [ "$LOG_STREAM" != "None" ]; then
        echo "Log Stream: $LOG_STREAM"
        echo ""
        echo "Last 100 log lines:"
        echo "=================================="
        aws logs get-log-events \
            --log-group-name "$LOG_GROUP" \
            --log-stream-name "$LOG_STREAM" \
            --region "$REGION" \
            --limit 100 \
            --query 'events[*].message' \
            --output text | tail -100
    else
        echo "No log stream found. The job may have failed before logging started."
    fi
fi

echo ""
echo "=================================="
echo ""
echo "To view full logs in CloudWatch Console:"
echo "https://console.aws.amazon.com/cloudwatch/home?region=$REGION#logsV2:log-groups/log-group/$LOG_GROUP"
