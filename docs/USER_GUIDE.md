# User Guide

## Overview

The FASTQ Analysis Platform allows you to manage FASTQ files uploaded via SFTP, register samples, and run analysis jobs on AWS Batch.

## Accessing the Platform

1. Open your web browser and navigate to the Flask application URL
2. You'll see the Dashboard with an overview of all projects

## User Accounts and Roles

- The initial administrator account is created in AWS Cognito during platform setup.
- After logging in as admin, create and manage all additional users from the Flask web interface.
- New users sign in with their temporary password once, then must set a new password in the app before continuing.
- Contact your system administrator if you need a new account or role change.

## Working with Projects

### Viewing Projects

- The Dashboard shows all available projects
- Click on a project to view its details

### Project Details

On the project detail page, you can:
- View all registered samples
- See uploaded FASTQ files
- Register new samples

## Registering Samples

### Step 1: Navigate to Project

1. Go to the Dashboard
2. Click on the project you want to work with

### Step 2: Register Sample

1. Click "Register New Sample" button
2. Fill in the form:
   - **Sample Name**: A descriptive name for your sample
   - **R1 FASTQ File**: Select the R1 FASTQ file (required)
   - **R2 FASTQ File**: Select the R2 FASTQ file (optional - leave as "None" for R1-only analysis)
   - **Metadata**: Optional JSON metadata
3. Click "Register Sample"

### Step 3: Verify Registration

- You'll be redirected to the sample detail page
- Verify the sample information is correct

## Editing Samples

1. Navigate to the sample detail page
2. Click "Edit Sample"
3. Modify the sample name, FASTQ paths, or metadata
4. Click "Save Changes"

## Deleting Samples

1. Navigate to the sample detail page
2. Click "Delete Sample"
3. Confirm the deletion

**Note**: You cannot delete a sample that has running analysis jobs.

## Launching Analysis

### Step 1: Select Sample

1. Navigate to the sample detail page
2. Click "Launch Analysis"

### Step 2: Configure Analysis

1. Review the sample information
2. Optionally add analysis parameters as JSON
3. Click "Launch Analysis"

### Step 3: Monitor Job

- The job will appear in the "Analysis Jobs" section
- Status will update automatically:
  - **Queued**: Job is waiting to start
  - **Running**: Analysis is in progress
  - **Succeeded**: Analysis completed successfully
  - **Failed**: Analysis encountered an error

## Viewing Results

### Step 1: Access Results

1. Navigate to the sample detail page
2. Find the completed job in the "Analysis Jobs" table
3. Click "View Results"

### Step 2: Download Files

- All result files are listed in a table
- Click "Download" next to any file to download it
- Files are available for 1 hour via the download link

## Managing Jobs

### View All Jobs

1. Click "Jobs" in the navigation bar
2. View all analysis jobs across all projects
3. Filter by status using the dropdown

### Job Information

Each job shows:
- Job ID
- Sample ID
- Analysis ID
- Run number
- Status
- Submission time

## File Upload via SFTP

### Connecting to SFTP

1. Obtain SFTP credentials from your administrator
2. Use an SFTP client (FileZilla, WinSCP, command line)
3. Connect to the SFTP server endpoint

### Uploading Files

1. Navigate to your project folder: `/ngs-uploads/<project_id>/input/`
2. Upload your FASTQ files:
   - `sampleA_R1.fastq.gz`
   - `sampleA_R2.fastq.gz` (optional)
3. Files will appear in the web interface after upload

### File Naming Convention

- R1 files should end with `_R1.fastq.gz`
- R2 files should end with `_R2.fastq.gz`
- Use descriptive names that include the sample identifier

## Best Practices

1. **File Organization**: Keep related files together in the same project folder
2. **Sample Naming**: Use consistent, descriptive sample names
3. **Metadata**: Add relevant metadata when registering samples
4. **Monitoring**: Check job status regularly, especially for long-running analyses
5. **Results**: Download and backup important results promptly

## Troubleshooting

### Sample Registration Issues

- **File not found**: Ensure the FASTQ file exists in S3 and the path is correct
- **Invalid file**: Verify the file is a valid FASTQ format

### Analysis Job Issues

- **Job stuck in Queued**: Check if Batch compute environment has capacity
- **Job Failed**: Check CloudWatch logs for error details
- **No results**: Verify the analysis pipeline completed successfully

### File Download Issues

- **Link expired**: Generate a new download link
- **Access denied**: Verify you have permissions to access the S3 bucket

## Support

For technical issues or questions, contact your system administrator.

