#!/bin/bash
# EC2 User Data Script - Runs on instance launch
# This script sets up the Flask application automatically

set -e

# Update system
yum update -y

# Install Python and dependencies
yum install -y python3.9 python3.9-pip git

# Install Miniconda
cd /home/ec2-user
wget https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh
bash Miniconda3-latest-Linux-x86_64.sh -b -p /home/ec2-user/miniconda3
rm Miniconda3-latest-Linux-x86_64.sh

# Add conda to PATH
echo 'export PATH="/home/ec2-user/miniconda3/bin:$PATH"' >> /home/ec2-user/.bashrc
source /home/ec2-user/.bashrc

# Create conda environment
/home/ec2-user/miniconda3/bin/conda create -n ngs-flask python=3.9 -y

# Install gunicorn
/home/ec2-user/miniconda3/envs/ngs-flask/bin/pip install gunicorn

# Create application directory
mkdir -p /home/ec2-user/flask-app

# Set permissions
chown -R ec2-user:ec2-user /home/ec2-user/flask-app
chown -R ec2-user:ec2-user /home/ec2-user/miniconda3

# Note: Application files should be uploaded separately
# via git clone, S3 sync, or manual upload

echo "EC2 instance setup complete!"
echo "Next steps:"
echo "1. SSH into instance"
echo "2. cd ~/flask-app"
echo "3. Upload application files"
echo "4. conda activate ngs-flask"
echo "5. pip install -r requirements.txt"
echo "6. Set up systemd service"

