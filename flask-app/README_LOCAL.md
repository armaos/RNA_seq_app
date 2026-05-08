# Local Development Quick Start

## Quick Setup

1. **Create conda environment:**
   ```bash
   conda create -n ngs-flask python=3.9 -y
   conda activate ngs-flask
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment:**
   ```bash
   cp .env.example .env
   # Edit .env with your AWS credentials and bucket names
   ```

4. **Run the application:**
   ```bash
   python app.py
   ```

5. **Open in browser:**
   ```
   http://localhost:5000
   ```

## Detailed Instructions

See `../docs/LOCAL_DEVELOPMENT.md` for complete setup guide.

## Troubleshooting

- **Import errors**: Make sure conda environment is activated
- **AWS errors**: Check AWS credentials with `aws sts get-caller-identity`
- **Port in use**: Change port in `app.py` or kill process using port 5000

