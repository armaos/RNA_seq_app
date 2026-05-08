"""
Flask Web Application for FASTQ Upload, Management & Analysis Platform
"""
import os
import re
import json
import uuid
import logging
import jwt
import requests
import threading
from datetime import datetime
from decimal import Decimal
from functools import lru_cache, wraps
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file, session, Response
from flask_session import Session
import boto3
from botocore.exceptions import ClientError
from werkzeug.utils import secure_filename

logger = logging.getLogger(__name__)


def decimal_to_json_number(value):
    """Preserve integer Decimals as int to avoid 4.0-style thread values."""
    if not isinstance(value, Decimal):
        return value
    return int(value) if value == value.to_integral_value() else float(value)


def convert_decimals_for_json(obj):
    """Recursively convert Decimals to JSON-safe numbers."""
    if isinstance(obj, Decimal):
        return decimal_to_json_number(obj)
    if isinstance(obj, dict):
        return {k: convert_decimals_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [convert_decimals_for_json(v) for v in obj]
    return obj

# Load .env file if it exists (for local development)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # python-dotenv not installed, skip
    pass

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')
app.config['SESSION_TYPE'] = 'filesystem'
Session(app)

# Add JSON filter for templates
@app.template_filter('tojson')
def tojson_filter(obj):
    return json.dumps(obj, indent=2)

# AWS Configuration
AWS_REGION = os.environ.get('AWS_REGION', 'us-east-1')
UPLOADS_BUCKET = os.environ.get('UPLOADS_BUCKET', 'ngs-platform-uploads-prod')
RESULTS_BUCKET = os.environ.get('RESULTS_BUCKET', 'ngs-platform-results-prod')
PROJECTS_TABLE = os.environ.get('PROJECTS_TABLE', 'ngs-platform-projects-prod')
SAMPLES_TABLE = os.environ.get('SAMPLES_TABLE', 'ngs-platform-samples-prod')
ANALYSIS_JOBS_TABLE = os.environ.get('ANALYSIS_JOBS_TABLE', 'ngs-platform-analysis-jobs-prod')
AUDIT_LOGS_TABLE = os.environ.get('AUDIT_LOGS_TABLE', 'ngs-platform-audit-logs-prod')
COGNITO_USER_POOL_ID = os.environ.get('COGNITO_USER_POOL_ID', '')
COGNITO_CLIENT_ID = os.environ.get('COGNITO_CLIENT_ID', '')
BATCH_QUEUE_NAME = os.environ.get('BATCH_QUEUE_NAME', 'ngs-platform-job-queue-prod')
BATCH_QUEUE_NAME_SMALL = os.environ.get('BATCH_QUEUE_NAME_SMALL', '')
BATCH_QUEUE_NAME_HIGH = os.environ.get('BATCH_QUEUE_NAME_HIGH', '')
BATCH_JOB_DEFINITION = os.environ.get('BATCH_JOB_DEFINITION', 'ngs-platform-analysis-job-def-prod')
BATCH_LOG_GROUP = os.environ.get('BATCH_LOG_GROUP', '/ngs-platform/batch/prod')
BATCH_JOB_DEFINITION_SMALL = os.environ.get('BATCH_JOB_DEFINITION_SMALL', '')
BATCH_JOB_DEFINITION_HIGH = os.environ.get('BATCH_JOB_DEFINITION_HIGH', '')
BATCH_JOB_DEFINITION_VCPUS = int(os.environ.get('BATCH_JOB_DEFINITION_VCPUS', '8'))
BATCH_JOB_DEFINITION_MEMORY = int(os.environ.get('BATCH_JOB_DEFINITION_MEMORY', '62000'))
BATCH_JOB_DEFINITION_SMALL_VCPUS = int(os.environ.get('BATCH_JOB_DEFINITION_SMALL_VCPUS', '8'))
BATCH_JOB_DEFINITION_SMALL_MEMORY = int(os.environ.get('BATCH_JOB_DEFINITION_SMALL_MEMORY', '31000'))
BATCH_JOB_DEFINITION_HIGH_VCPUS = int(os.environ.get('BATCH_JOB_DEFINITION_HIGH_VCPUS', '16'))
BATCH_JOB_DEFINITION_HIGH_MEMORY = int(os.environ.get('BATCH_JOB_DEFINITION_HIGH_MEMORY', '124000'))

ANALYSIS_JOB_DEFINITION_OPTIONS = []
if BATCH_JOB_DEFINITION_SMALL:
    ANALYSIS_JOB_DEFINITION_OPTIONS.append({
        'key': 'small',
        'name': BATCH_JOB_DEFINITION_SMALL,
        'label': 'Standard',
        'vcpus': BATCH_JOB_DEFINITION_SMALL_VCPUS,
        'memory': BATCH_JOB_DEFINITION_SMALL_MEMORY,
        'job_queue': BATCH_QUEUE_NAME_SMALL if BATCH_QUEUE_NAME_SMALL else BATCH_QUEUE_NAME
    })
if BATCH_JOB_DEFINITION:
    ANALYSIS_JOB_DEFINITION_OPTIONS.append({
        'key': 'medium',
        'name': BATCH_JOB_DEFINITION,
        'label': 'High',
        'vcpus': BATCH_JOB_DEFINITION_VCPUS,
        'memory': BATCH_JOB_DEFINITION_MEMORY,
        'job_queue': BATCH_QUEUE_NAME
    })
if BATCH_JOB_DEFINITION_HIGH:
    ANALYSIS_JOB_DEFINITION_OPTIONS.append({
        'key': 'high',
        'name': BATCH_JOB_DEFINITION_HIGH,
        'label': 'XL',
        'vcpus': BATCH_JOB_DEFINITION_HIGH_VCPUS,
        'memory': BATCH_JOB_DEFINITION_HIGH_MEMORY,
        'job_queue': BATCH_QUEUE_NAME_HIGH if BATCH_QUEUE_NAME_HIGH else BATCH_QUEUE_NAME
    })

# AWS Clients
s3_client = boto3.client('s3', region_name=AWS_REGION)
dynamodb = boto3.resource('dynamodb', region_name=AWS_REGION)
batch_client = boto3.client('batch', region_name=AWS_REGION)
ec2_client = boto3.client('ec2', region_name=AWS_REGION)
cognito_client = boto3.client('cognito-idp', region_name=AWS_REGION)
logs_client = boto3.client('logs', region_name=AWS_REGION)

# DynamoDB Tables
projects_table = dynamodb.Table(PROJECTS_TABLE)
samples_table = dynamodb.Table(SAMPLES_TABLE)
analysis_jobs_table = dynamodb.Table(ANALYSIS_JOBS_TABLE)
audit_logs_table = dynamodb.Table(AUDIT_LOGS_TABLE)

# Default analysis parameters (Vectorlabs pipeline: Trinity, RSEM, BLAST, id_chains+summarise)
DEFAULT_ANALYSIS_PARAMETERS = {
    "trinity_threads": 6,
    "trinity_max_memory": "50G",
    "trinity_heap_space": "60G",
    "rsem_threads": 6,
    "blast_threads": 6,
    "blast_max_hits": 200,
    "blast_evalue": "1e-4",
    # Profiling mode (Vectorlabs "run-profile" behavior).
    # Values:
    # - "none": disable profiling (current 4-step pipeline)
    # - "profile": enable profile workflow (filter reads -> resample -> iterate -> coalesce)
    "profile_mode": "profile",
    "profile_name": "P1",
}


def parse_memory_string_to_mb(value):
    """
    Parse Trinity-style memory strings (e.g. '25G', '14000M', '32GiB') to megabytes.
    Uses binary GiB (1G = 1024 MiB) to match typical Linux / Trinity usage.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(' ', '')
    if not s:
        return None
    m = re.match(r'^(\d+(?:\.\d+)?)\s*([A-Za-z]*)$', s)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or 'M').upper()
    if unit in ('', 'M', 'MB', 'MIB', 'MI'):
        return num
    if unit in ('G', 'GB', 'GIB', 'GI'):
        return num * 1024.0
    if unit in ('T', 'TB', 'TIB', 'TI'):
        return num * 1024.0 * 1024.0
    return None


def get_compute_limits_for_job_definition_name(job_definition_name):
    """Return (vcpus, memory_mb) for a Batch job definition name."""
    for opt in ANALYSIS_JOB_DEFINITION_OPTIONS:
        if opt.get('name') == job_definition_name:
            return int(opt['vcpus']), int(opt['memory'])
    return int(BATCH_JOB_DEFINITION_VCPUS), int(BATCH_JOB_DEFINITION_MEMORY)


def validate_analysis_params_vs_compute(analysis_params, vcpus, memory_mb):
    """
    Ensure thread counts and memory requests fit the selected AWS Batch job definition.
    Returns a list of human-readable error strings (empty if OK).
    """
    errors = []
    if not isinstance(analysis_params, dict):
        return ['Invalid parameters object.']

    for key in ('trinity_threads', 'rsem_threads', 'blast_threads'):
        if key not in analysis_params:
            continue
        try:
            val = int(float(analysis_params[key]))
        except (TypeError, ValueError):
            continue
        if val > vcpus:
            errors.append(
                f'{key}={val} exceeds selected compute vCPUs ({vcpus}). '
                f'Lower {key} to {vcpus} or less, or choose a larger compute size.'
            )

    for key in ('trinity_max_memory', 'trinity_heap_space'):
        if key not in analysis_params:
            continue
        raw = analysis_params[key]
        parsed = parse_memory_string_to_mb(raw)
        if parsed is None:
            errors.append(
                f'{key}={raw!r} is not a valid memory string. Use forms like "20G" or "14000M".'
            )
            continue
        if parsed > float(memory_mb) + 1e-3:
            gib = memory_mb / 1024.0
            errors.append(
                f'{key}={raw!r} ({parsed:.0f} MiB) exceeds job container memory ({memory_mb} MiB ≈ {gib:.1f} GiB). '
                f'Lower memory settings or choose a larger compute size.'
            )

    return errors


def _batch_name_from_arn(value):
    """Return the trailing resource name from a Batch ARN or raw name."""
    if not value:
        return value
    text = str(value)
    return text.rsplit('/', 1)[-1]


@lru_cache(maxsize=32)
def get_queue_capacity_limits(job_queue_name_or_arn):
    """Best-effort max (vcpus, memory) supported by the queue's attached CEs."""
    queue_name = _batch_name_from_arn(job_queue_name_or_arn)
    try:
        queues = batch_client.describe_job_queues(jobQueues=[queue_name]).get('jobQueues', [])
        if not queues:
            return None

        ce_arns = [
            entry.get('computeEnvironment')
            for entry in queues[0].get('computeEnvironmentOrder', [])
            if entry.get('computeEnvironment')
        ]
        if not ce_arns:
            return None

        compute_envs = batch_client.describe_compute_environments(
            computeEnvironments=ce_arns
        ).get('computeEnvironments', [])

        instance_types = set()
        ce_names = []
        for ce in compute_envs:
            ce_names.append(ce.get('computeEnvironmentName', 'unknown'))
            for instance_type in ce.get('computeResources', {}).get('instanceTypes', []):
                normalized = str(instance_type).strip()
                if not normalized:
                    continue
                # AWS "optimal*" placeholders are scheduler-managed and not reliably
                # mappable to a concrete memory ceiling here.
                if normalized.startswith('optimal'):
                    logger.warning(
                        'Skipping queue capacity validation for %s because CE %s uses %s',
                        queue_name,
                        ce.get('computeEnvironmentName'),
                        normalized,
                    )
                    return None
                instance_types.add(normalized)

        if not instance_types:
            return None

        instance_info = ec2_client.describe_instance_types(
            InstanceTypes=sorted(instance_types)
        ).get('InstanceTypes', [])
        if not instance_info:
            return None

        max_vcpus = max(
            int(item.get('VCpuInfo', {}).get('DefaultVCpus', 0) or 0)
            for item in instance_info
        )
        max_memory_mb = max(
            int(item.get('MemoryInfo', {}).get('SizeInMiB', 0) or 0)
            for item in instance_info
        )
        return {
            'queue_name': queue_name,
            'compute_environments': ce_names,
            'instance_types': sorted(instance_types),
            'max_vcpus': max_vcpus,
            'max_memory_mb': max_memory_mb,
        }
    except Exception as exc:
        logger.warning('Unable to determine Batch queue capacity for %s: %s', queue_name, exc)
        return None


def validate_job_definition_vs_queue_capacity(job_definition_name, job_queue_name_or_arn):
    """Reject submissions when job definition requests exceed live queue capacity."""
    vcpus, memory_mb = get_compute_limits_for_job_definition_name(job_definition_name)
    limits = get_queue_capacity_limits(job_queue_name_or_arn)
    if not limits:
        return []

    max_vcpus = int(limits['max_vcpus'])
    max_memory_mb = int(limits['max_memory_mb'])
    if vcpus <= max_vcpus and memory_mb <= max_memory_mb:
        return []

    queue_name = limits['queue_name']
    instance_types = ', '.join(limits['instance_types'])
    max_memory_gib = max_memory_mb / 1024.0
    return [
        (
            f"Selected job definition '{job_definition_name}' requests {vcpus} vCPU / {memory_mb} MiB, "
            f"but queue '{queue_name}' currently tops out at {max_vcpus} vCPU / "
            f"{max_memory_mb} MiB ({max_memory_gib:.1f} GiB) "
            f"across instance types: {instance_types}. Choose a different compute tier "
            f"or redeploy the Batch infrastructure/job queue mapping."
        )
    ]


def get_job_definition_limits_for_templates():
    """JSON-serializable limits for Launch / Re-run UI validation."""
    out = []
    for opt in ANALYSIS_JOB_DEFINITION_OPTIONS:
        out.append({
            'name': opt['name'],
            'label': opt.get('label', opt['name']),
            'vcpus': int(opt['vcpus']),
            'memory_mb': int(opt['memory']),
        })
    if not out:
        out.append({
            'name': BATCH_JOB_DEFINITION,
            'label': 'Default',
            'vcpus': int(BATCH_JOB_DEFINITION_VCPUS),
            'memory_mb': int(BATCH_JOB_DEFINITION_MEMORY),
        })
    return out


def resolve_default_job_definition_for_results_page(job):
    """Prefer job-stored job definition when re-running from results."""
    if not job:
        return (
            ANALYSIS_JOB_DEFINITION_OPTIONS[0]['name']
            if ANALYSIS_JOB_DEFINITION_OPTIONS
            else BATCH_JOB_DEFINITION
        )
    stored = job.get('job_definition')
    if stored and ANALYSIS_JOB_DEFINITION_OPTIONS:
        allowed = {o['name'] for o in ANALYSIS_JOB_DEFINITION_OPTIONS}
        if stored in allowed:
            return stored
    return (
        ANALYSIS_JOB_DEFINITION_OPTIONS[0]['name']
        if ANALYSIS_JOB_DEFINITION_OPTIONS
        else BATCH_JOB_DEFINITION
    )


def convert_floats_to_decimals(obj):
    """Recursively convert float values to Decimal for DynamoDB compatibility"""
    if isinstance(obj, float):
        return Decimal(str(obj))
    elif isinstance(obj, dict):
        return {key: convert_floats_to_decimals(value) for key, value in obj.items()}
    elif isinstance(obj, list):
        return [convert_floats_to_decimals(item) for item in obj]
    else:
        return obj


def get_cognito_jwks():
    """Get Cognito JWKS (JSON Web Key Set) for token verification"""
    jwks_url = f'https://cognito-idp.{AWS_REGION}.amazonaws.com/{COGNITO_USER_POOL_ID}/.well-known/jwks.json'
    try:
        response = requests.get(jwks_url)
        return response.json()
    except Exception as e:
        logger.error(f"Error fetching JWKS: {str(e)}")
        return None


def verify_cognito_token(token):
    """Verify Cognito JWT token and return decoded payload"""
    try:
        # Get JWKS
        jwks = get_cognito_jwks()
        if not jwks:
            return None
        
        # Decode token header to get key ID
        unverified_header = jwt.get_unverified_header(token)
        kid = unverified_header.get('kid')
        
        # Find the key in JWKS
        key = None
        for jwk in jwks.get('keys', []):
            if jwk.get('kid') == kid:
                key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
                break
        
        if not key:
            return None
        
        # Verify and decode token
        decoded = jwt.decode(
            token,
            key,
            algorithms=['RS256'],
            audience=COGNITO_CLIENT_ID,
            issuer=f'https://cognito-idp.{AWS_REGION}.amazonaws.com/{COGNITO_USER_POOL_ID}'
        )
        return decoded
    except Exception as e:
        logger.error(f"Error verifying token: {str(e)}")
        return None


def get_current_user():
    """Get current user from session"""
    # First try to get from session (set during login)
    if 'username' in session:
        email = session.get('email', '')
        username = session.get('username', '')
        
        # If email not in session, try to get from Cognito
        if not email or '@' not in email:
            # If username is an email, use it
            if '@' in username:
                email = username
                session['email'] = email  # Update session
            # Otherwise, try to fetch from Cognito
            elif username and username != 'anonymous':
                try:
                    user_detail = cognito_client.admin_get_user(
                        UserPoolId=COGNITO_USER_POOL_ID,
                        Username=username
                    )
                    user_attrs = user_detail.get('UserAttributes', [])
                    attributes = {attr['Name']: attr['Value'] for attr in user_attrs} if user_attrs else {}
                    email = attributes.get('email', '')
                    if email:
                        session['email'] = email  # Update session with email
                except Exception as e:
                    logger.warning(f"Could not fetch email for user {username}: {str(e)}")
        
        return {
            'username': username,
            'email': email or username,
            'role': session.get('user_role', 'user')
        }
    
    # Fallback: Try to decode ID token if available
    if 'id_token' in session:
        try:
            id_token = session['id_token']
            decoded = verify_cognito_token(id_token)
            if decoded:
                return {
                    'username': decoded.get('cognito:username', decoded.get('username', '')),
                    'email': decoded.get('email', ''),
                    'role': decoded.get('custom:role', 'user')
                }
        except Exception as e:
            logger.warning(f"Error decoding ID token: {str(e)}")
    
    return None


@app.before_request
def ensure_email_in_session():
    """Ensure email is in session for authenticated users"""
    if 'username' in session and session.get('username') != 'anonymous':
        # If email is missing or not a valid email, try to get it
        if not session.get('email') or '@' not in session.get('email', ''):
            user = get_current_user()
            if user and user.get('email') and '@' in user.get('email', ''):
                session['email'] = user.get('email')


def is_authenticated():
    """Check if user is authenticated"""
    return get_current_user() is not None


def is_admin():
    """Check if current user is admin"""
    user = get_current_user()
    return user and user.get('role') == 'admin'


def log_audit(action, details=None, resource_type=None, resource_id=None, actor=None):
    """Log user action to audit log"""
    user = actor or get_current_user()
    username = user.get('username', 'anonymous') if user else 'anonymous'
    email = user.get('email', '') if user else ''
    
    log_id = str(uuid.uuid4())
    timestamp = datetime.utcnow().isoformat()
    
    log_entry = {
        'timestamp': timestamp,
        'log_id': log_id,
        'username': username,
        'email': email,  # Store email for easier display
        'action': action,
        'details': json.dumps(details) if details else None,
        'resource_type': resource_type,
        'resource_id': resource_id
    }
    
    try:
        audit_logs_table.put_item(Item=log_entry)
    except Exception as e:
        logger.error(f"Error logging audit: {str(e)}")


def login_required(f):
    """Decorator to require authentication"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_authenticated():
            flash('Please log in to access this page', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    """Decorator to require admin role"""
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if not is_admin():
            flash('Admin access required', 'error')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


def generate_analysis_id():
    """Generate a unique analysis ID"""
    return f"analysis{str(uuid.uuid4()).replace('-', '')[:12]}"


def generate_sample_id(project_id, sample_name):
    """Generate a unique sample ID"""
    return f"{project_id}_{sample_name}_{str(uuid.uuid4())[:8]}"


def _finalize_login(auth_result, username):
    """Store auth tokens and user details in session after successful Cognito auth."""
    session['access_token'] = auth_result['AccessToken']
    session['id_token'] = auth_result['IdToken']
    if auth_result.get('RefreshToken'):
        session['refresh_token'] = auth_result['RefreshToken']

    # Get user details from ID token (JWT) or directly from Cognito
    user_info = None
    try:
        # Try to decode ID token first (it's a JWT with user info)
        decoded_id = verify_cognito_token(auth_result['IdToken'])
        if decoded_id:
            user_info = {
                'username': decoded_id.get('cognito:username', decoded_id.get('username', username)),
                'email': decoded_id.get('email', ''),
                'role': decoded_id.get('custom:role', 'user')
            }
    except Exception as e:
        logger.warning(f"Could not decode ID token: {str(e)}")

    # Fallback: Get user info directly from Cognito
    if not user_info:
        try:
            user_response = cognito_client.admin_get_user(
                UserPoolId=COGNITO_USER_POOL_ID,
                Username=username
            )
            attributes = {attr['Name']: attr['Value'] for attr in user_response.get('UserAttributes', [])}
            user_info = {
                'username': username,
                'email': attributes.get('email', ''),
                'role': attributes.get('custom:role', 'user')
            }
        except Exception as e:
            logger.warning(f"Could not get user info from Cognito: {str(e)}")
            # Use basic info as fallback
            user_info = {
                'username': username,
                'email': '',
                'role': 'user'
            }

    # Store user info in session for template access
    session['username'] = user_info.get('username', username)
    session['email'] = user_info.get('email', '')
    session['user_role'] = user_info.get('role', 'user')

    # Clear any pending first-login challenge state
    session.pop('challenge_session', None)
    session.pop('challenge_username', None)

    return user_info


@app.route('/login', methods=['GET', 'POST'])
def login():
    """User login with Cognito"""
    if request.method == 'GET':
        return render_template('login.html')
    
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    
    if not username or not password:
        flash('Username and password are required', 'error')
        return redirect(url_for('login'))
    
    try:
        # Clear stale password challenge state before a fresh login attempt
        session.pop('challenge_session', None)
        session.pop('challenge_username', None)

        # Authenticate with Cognito
        # Using USER_PASSWORD_AUTH since the client has ALLOW_USER_PASSWORD_AUTH enabled
        response = cognito_client.initiate_auth(
            ClientId=COGNITO_CLIENT_ID,
            AuthFlow='USER_PASSWORD_AUTH',
            AuthParameters={
                'USERNAME': username,
                'PASSWORD': password
            }
        )

        if response.get('ChallengeName') == 'NEW_PASSWORD_REQUIRED':
            session['challenge_session'] = response.get('Session')
            session['challenge_username'] = username
            flash('You must set a new password before continuing.', 'info')
            return redirect(url_for('change_password'))

        auth_result = response.get('AuthenticationResult')
        if not auth_result:
            flash('Login failed: unexpected authentication response from Cognito.', 'error')
            logger.error(f"Unexpected Cognito auth response: {response}")
            return redirect(url_for('login'))

        user_info = _finalize_login(auth_result, username)
        
        log_audit('login', {'ip': request.remote_addr, 'email': user_info.get('email', '')})
        
        # Use email for welcome message, fallback to username if email not available
        display_name = user_info.get('email', '') or user_info.get('username', username)
        flash(f'Welcome, {display_name}!', 'success')
        return redirect(request.args.get('next') or url_for('index'))
    
    except ClientError as e:
        error_code = e.response['Error']['Code']
        error_message = e.response['Error'].get('Message', '')
        logger.error(f"Cognito error: {error_code} - {error_message}")
        
        if error_code == 'NotAuthorizedException':
            flash('Invalid username or password', 'error')
        elif error_code == 'UserNotConfirmedException':
            flash('User account is not confirmed. Please contact administrator.', 'error')
        elif error_code == 'InvalidParameterException':
            # This usually means the auth flow is not enabled for the client
            flash(f'Authentication configuration error: {error_message}. Please check Cognito client settings.', 'error')
            logger.error(f"InvalidParameterException details: {error_message}")
        else:
            flash(f'Login error: {error_code} - {error_message}', 'error')
        return redirect(url_for('login'))
    except Exception as e:
        logger.error(f"Error during login: {str(e)}", exc_info=True)
        flash(f'Error during login: {str(e)}', 'error')
        return redirect(url_for('login'))


@app.route('/change-password', methods=['GET', 'POST'])
def change_password():
    """Handle first-login password change challenge from Cognito."""
    challenge_session = session.get('challenge_session')
    challenge_username = session.get('challenge_username')

    if not challenge_session or not challenge_username:
        flash('No password change is pending. Please log in.', 'error')
        return redirect(url_for('login'))

    if request.method == 'GET':
        return render_template('change_password.html', username=challenge_username)

    new_password = request.form.get('new_password', '')
    confirm_password = request.form.get('confirm_password', '')

    if not new_password or not confirm_password:
        flash('New password and confirmation are required.', 'error')
        return redirect(url_for('change_password'))

    if new_password != confirm_password:
        flash('Passwords do not match.', 'error')
        return redirect(url_for('change_password'))

    try:
        response = cognito_client.respond_to_auth_challenge(
            ClientId=COGNITO_CLIENT_ID,
            ChallengeName='NEW_PASSWORD_REQUIRED',
            Session=challenge_session,
            ChallengeResponses={
                'USERNAME': challenge_username,
                'NEW_PASSWORD': new_password
            }
        )

        auth_result = response.get('AuthenticationResult')
        if not auth_result:
            flash('Password change failed: unexpected response from Cognito.', 'error')
            logger.error(f"Unexpected challenge response payload: {response}")
            return redirect(url_for('login'))

        user_info = _finalize_login(auth_result, challenge_username)
        log_audit('login', {'ip': request.remote_addr, 'email': user_info.get('email', ''), 'first_login_password_change': True})

        display_name = user_info.get('email', '') or user_info.get('username', challenge_username)
        flash(f'Password updated. Welcome, {display_name}!', 'success')
        return redirect(url_for('index'))
    except ClientError as e:
        error_code = e.response['Error']['Code']
        error_message = e.response['Error'].get('Message', '')
        logger.error(f"Cognito password-change error: {error_code} - {error_message}")

        if error_code == 'InvalidPasswordException':
            flash(f'Password does not meet policy requirements: {error_message}', 'error')
        elif error_code == 'NotAuthorizedException':
            flash('Password change session expired. Please log in again.', 'error')
            session.pop('challenge_session', None)
            session.pop('challenge_username', None)
            return redirect(url_for('login'))
        else:
            flash(f'Password change error: {error_code} - {error_message}', 'error')
        return redirect(url_for('change_password'))
    except Exception as e:
        logger.error(f"Error during password change: {str(e)}", exc_info=True)
        flash(f'Error during password change: {str(e)}', 'error')
        return redirect(url_for('change_password'))


@app.route('/logout')
@login_required
def logout():
    """User logout"""
    user = get_current_user()
    log_audit('logout', {'username': user.get('username') if user else 'unknown'})
    
    # Clear session
    session.clear()
    flash('You have been logged out', 'info')
    return redirect(url_for('login'))


def discover_orphaned_projects():
    """Discover orphaned projects (S3 folders with files but no DynamoDB entry)"""
    orphaned = []
    try:
        # Get all existing project IDs from DynamoDB
        response = projects_table.scan(ProjectionExpression='project_id')
        existing_project_ids = {item['project_id'] for item in response.get('Items', [])}
        
        # List all prefixes in S3 uploads bucket
        paginator = s3_client.get_paginator('list_objects_v2')
        seen_folders = set()
        
        for page in paginator.paginate(Bucket=UPLOADS_BUCKET, Delimiter='/'):
            # CommonPrefixes gives us folder names (project IDs)
            for prefix_info in page.get('CommonPrefixes', []):
                folder_name = prefix_info['Prefix'].rstrip('/')
                project_id = folder_name
                
                # Skip if already seen or if project exists in DynamoDB
                if project_id in seen_folders or project_id in existing_project_ids:
                    continue
                
                seen_folders.add(project_id)
                
                # Check if this folder has any files (not just empty folder)
                input_prefix = f"{project_id}/input/"
                files_response = s3_client.list_objects_v2(
                    Bucket=UPLOADS_BUCKET,
                    Prefix=input_prefix,
                    MaxKeys=1
                )
                
                if files_response.get('KeyCount', 0) > 0:
                    # Count total files
                    all_files = s3_client.list_objects_v2(
                        Bucket=UPLOADS_BUCKET,
                        Prefix=input_prefix
                    )
                    file_count = all_files.get('KeyCount', 0)
                    
                    orphaned.append({
                        'project_id': project_id,
                        'file_count': file_count,
                        's3_path': f"s3://{UPLOADS_BUCKET}/{project_id}/input/"
                    })
        
        return orphaned
    except Exception as e:
        logger.error(f"Error discovering orphaned projects: {str(e)}")
        return []


@app.route('/')
@login_required
def index():
    """Dashboard - List all projects"""
    try:
        response = projects_table.scan()
        projects = response.get('Items', [])
        
        # Discover orphaned projects
        orphaned_projects = discover_orphaned_projects()
        
        # Get statistics
        stats = {
            'total_projects': len(projects),
            'total_samples': 0,
            'running_jobs': 0,
            'completed_jobs': 0,
            'orphaned_projects': len(orphaned_projects)
        }
        
        # Get sample count
        samples_response = samples_table.scan()
        stats['total_samples'] = len(samples_response.get('Items', []))
        
        # Get job counts
        jobs_response = analysis_jobs_table.scan()
        jobs = jobs_response.get('Items', [])
        stats['running_jobs'] = sum(1 for job in jobs if job.get('status') in ['queued', 'running'])
        stats['completed_jobs'] = sum(1 for job in jobs if job.get('status') == 'succeeded')
        
        return render_template('dashboard.html', 
                             projects=projects, 
                             orphaned_projects=orphaned_projects,
                             stats=stats)
    except Exception as e:
        flash(f'Error loading dashboard: {str(e)}', 'error')
        return render_template('dashboard.html', projects=[], orphaned_projects=[], stats={})


@app.route('/create-project', methods=['GET', 'POST'])
@admin_required
def create_project():
    """Create a new project"""
    if request.method == 'GET':
        return render_template('create_project.html')
    
    # POST - Create project
    try:
        project_id = request.form.get('project_id', '').strip()
        project_name = request.form.get('project_name', '').strip() or project_id
        description = request.form.get('description', '').strip() or None
        
        if not project_id:
            flash('Project ID is required', 'error')
            return redirect(url_for('create_project'))
        
        # Check if project already exists
        existing = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        if existing:
            flash(f'Project {project_id} already exists', 'error')
            return redirect(url_for('create_project'))
        
        # Create project record
        project = {
            'project_id': project_id,
            'project_name': project_name,
            'description': description,
            'created_at': datetime.utcnow().isoformat(),
            'created_by': get_current_user().get('username', 'unknown') if is_authenticated() else 'unknown',
            'status': 'active',
            's3_upload_path': f"s3://{UPLOADS_BUCKET}/{project_id}/input/"
        }
        
        projects_table.put_item(Item=project)
        
        log_audit('create_project', {'project_id': project_id, 'project_name': project_name}, 
                 'project', project_id)
        
        flash(f'Project {project_id} created successfully!', 'success')
        return redirect(url_for('project_detail', project_id=project_id))
    
    except Exception as e:
        flash(f'Error creating project: {str(e)}', 'error')
        return redirect(url_for('create_project'))


def pair_fastq_files(fastq_files):
    """Pair R1 and R2 FASTQ files based on naming patterns"""
    pairs = []
    single_r1 = []
    
    # Common patterns for R1/R2 pairing
    r1_patterns = ['_R1', '_r1', '.R1', '.r1', '_1', '.1']
    r2_patterns = ['_R2', '_r2', '.R2', '.r2', '_2', '.2']
    
    # Group files by base name
    r1_files = {}
    r2_files = {}
    other_files = []
    
    for file_path in fastq_files:
        filename = os.path.basename(file_path)
        is_r1 = any(pattern in filename for pattern in r1_patterns)
        is_r2 = any(pattern in filename for pattern in r2_patterns)
        
        if is_r1:
            # Extract base name (remove R1 pattern and extension)
            base_name = filename
            for pattern in r1_patterns:
                if pattern in base_name:
                    base_name = base_name.split(pattern)[0]
                    break
            # Remove common extensions
            for ext in ['.fastq.gz', '.fq.gz', '.fastq', '.fq']:
                if base_name.endswith(ext):
                    base_name = base_name[:-len(ext)]
                    break
            r1_files[base_name] = file_path
        elif is_r2:
            # Extract base name (remove R2 pattern and extension)
            base_name = filename
            for pattern in r2_patterns:
                if pattern in base_name:
                    base_name = base_name.split(pattern)[0]
                    break
            # Remove common extensions
            for ext in ['.fastq.gz', '.fq.gz', '.fastq', '.fq']:
                if base_name.endswith(ext):
                    base_name = base_name[:-len(ext)]
                    break
            r2_files[base_name] = file_path
        else:
            other_files.append(file_path)
    
    # Pair R1 and R2 files with matching base names
    for base_name, r1_path in r1_files.items():
        r2_path = r2_files.get(base_name)
        if r2_path:
            pairs.append({'r1': r1_path, 'r2': r2_path, 'sample_name': base_name})
        else:
            single_r1.append({'r1': r1_path, 'sample_name': base_name})
    
    # Add unpaired R2 files as single R1 (they'll be treated as R1-only)
    for base_name, r2_path in r2_files.items():
        if base_name not in r1_files:
            single_r1.append({'r1': r2_path, 'sample_name': base_name})
    
    # Add other files as single R1
    for file_path in other_files:
        base_name = os.path.basename(file_path).replace('.fastq.gz', '').replace('.fq.gz', '')
        single_r1.append({'r1': file_path, 'sample_name': base_name})
    
    return pairs, single_r1


@app.route('/orphaned-project/<project_id>/create', methods=['POST'])
@admin_required
def create_project_from_orphaned(project_id):
    """Create a project from an orphaned S3 folder and auto-register files as samples"""
    try:
        # Verify orphaned project exists
        orphaned_projects = discover_orphaned_projects()
        orphaned_ids = {op['project_id'] for op in orphaned_projects}
        
        if project_id not in orphaned_ids:
            flash(f'Orphaned project {project_id} not found', 'error')
            return redirect(url_for('index'))
        
        # Check if project already exists in DynamoDB
        existing = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        if existing:
            flash(f'Project {project_id} already exists in database', 'error')
            return redirect(url_for('index'))
        
        # Get project name from form or use project_id
        project_name = request.form.get('project_name', '').strip() or project_id
        description = request.form.get('description', '').strip() or None
        
        # Create project record
        project = {
            'project_id': project_id,
            'project_name': project_name,
            'description': description,
            'created_at': datetime.utcnow().isoformat(),
            'created_by': get_current_user().get('email', 'unknown') if is_authenticated() else 'unknown',
            'status': 'active',
            's3_upload_path': f"s3://{UPLOADS_BUCKET}/{project_id}/input/"
        }
        
        projects_table.put_item(Item=project)
        
        # List and pair FASTQ files
        input_prefix = f"{project_id}/input/"
        try:
            s3_objects = s3_client.list_objects_v2(
                Bucket=UPLOADS_BUCKET,
                Prefix=input_prefix
            )
            fastq_files = [obj['Key'] for obj in s3_objects.get('Contents', []) 
                          if obj['Key'].endswith(('.fastq.gz', '.fq.gz', '.fastq', '.fq'))]
        except ClientError:
            fastq_files = []
        
        # Pair files and create samples
        pairs, single_r1 = pair_fastq_files(fastq_files)
        samples_created = 0
        
        # Register paired samples
        for pair in pairs:
            sample_name = pair['sample_name']
            sample_id = generate_sample_id(project_id, sample_name)
            
            sample = {
                'project_id': project_id,
                'sample_id': sample_id,
                'sample_name': sample_name,
                'r1_fastq_path': pair['r1'],
                'r2_fastq_path': pair['r2'],
                'registered_at': datetime.utcnow().isoformat(),
                'registered_by': get_current_user().get('email', 'unknown') if is_authenticated() else 'unknown',
                'status': 'registered',
                'metadata': {}
            }
            
            samples_table.put_item(Item=sample)
            samples_created += 1
        
        # Register single R1 samples
        for single in single_r1:
            sample_name = single['sample_name']
            sample_id = generate_sample_id(project_id, sample_name)
            
            sample = {
                'project_id': project_id,
                'sample_id': sample_id,
                'sample_name': sample_name,
                'r1_fastq_path': single['r1'],
                'r2_fastq_path': None,
                'registered_at': datetime.utcnow().isoformat(),
                'registered_by': get_current_user().get('email', 'unknown') if is_authenticated() else 'unknown',
                'status': 'registered',
                'metadata': {}
            }
            
            samples_table.put_item(Item=sample)
            samples_created += 1
        
        log_audit('create_project_from_orphaned', {
            'project_id': project_id,
            'project_name': project_name,
            'samples_created': samples_created
        }, 'project', project_id)
        
        flash(f'Project {project_id} created successfully with {samples_created} sample(s) registered!', 'success')
        return redirect(url_for('project_detail', project_id=project_id))
    
    except Exception as e:
        logger.error(f"Error creating project from orphaned: {str(e)}")
        flash(f'Error creating project: {str(e)}', 'error')
        return redirect(url_for('index'))


@app.route('/orphaned-project/<project_id>/delete', methods=['POST'])
@admin_required
def delete_orphaned_project(project_id):
    """Delete an orphaned project (S3 folder and all files)"""
    try:
        # Verify orphaned project exists
        orphaned_projects = discover_orphaned_projects()
        orphaned_ids = {op['project_id'] for op in orphaned_projects}
        
        if project_id not in orphaned_ids:
            flash(f'Orphaned project {project_id} not found', 'error')
            return redirect(url_for('index'))
        
        # Check if project exists in DynamoDB (should not)
        existing = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        if existing:
            flash(f'Project {project_id} exists in database. Use project deletion instead.', 'error')
            return redirect(url_for('index'))
        
        # Delete all S3 files in the project folder
        project_prefix = f"{project_id}/"
        deleted_files = 0
        try:
            paginator = s3_client.get_paginator('list_objects_v2')
            pages = paginator.paginate(Bucket=UPLOADS_BUCKET, Prefix=project_prefix)
            for page in pages:
                if 'Contents' in page:
                    objects = [{'Key': obj['Key']} for obj in page['Contents']]
                    if objects:
                        s3_client.delete_objects(
                            Bucket=UPLOADS_BUCKET,
                            Delete={'Objects': objects}
                        )
                        deleted_files += len(objects)
        except Exception as e:
            logger.warning(f"Error deleting S3 files: {str(e)}")
        
        # Also check results bucket
        results_deleted = 0
        try:
            paginator = s3_client.get_paginator('list_objects_v2')
            pages = paginator.paginate(Bucket=RESULTS_BUCKET, Prefix=project_prefix)
            for page in pages:
                if 'Contents' in page:
                    objects = [{'Key': obj['Key']} for obj in page['Contents']]
                    if objects:
                        s3_client.delete_objects(
                            Bucket=RESULTS_BUCKET,
                            Delete={'Objects': objects}
                        )
                        results_deleted += len(objects)
        except Exception as e:
            logger.warning(f"Error deleting S3 results: {str(e)}")
        
        log_audit('delete_orphaned_project', {
            'project_id': project_id,
            's3_files_deleted': deleted_files,
            's3_results_deleted': results_deleted
        }, 'project', project_id)
        
        flash(f'Orphaned project {project_id} deleted successfully. Removed {deleted_files + results_deleted} S3 files.', 'success')
        return redirect(url_for('index'))
    
    except Exception as e:
        logger.error(f"Error deleting orphaned project: {str(e)}")
        flash(f'Error deleting orphaned project: {str(e)}', 'error')
        return redirect(url_for('index'))


@app.route('/project/<project_id>')
@login_required
def project_detail(project_id):
    """Project detail page - List samples and uploaded files"""
    try:
        # Get project
        project = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        if not project:
            flash('Project not found', 'error')
            return redirect(url_for('index'))
        
        # Get samples for this project (using composite key - no GSI needed!)
        samples_response = samples_table.query(
            KeyConditionExpression='project_id = :pid',
            ExpressionAttributeValues={':pid': project_id}
        )
        samples = samples_response.get('Items', [])
        
        # List uploaded files in S3
        upload_path = f"{project_id}/input/"
        try:
            s3_objects = s3_client.list_objects_v2(
                Bucket=UPLOADS_BUCKET,
                Prefix=upload_path
            )
            uploaded_files = s3_objects.get('Contents', [])
        except ClientError:
            uploaded_files = []
        
        return render_template('project_detail.html', 
                             project=project, 
                             samples=samples,
                             uploaded_files=uploaded_files,
                             uploads_bucket=UPLOADS_BUCKET)
    except Exception as e:
        flash(f'Error loading project: {str(e)}', 'error')
        return redirect(url_for('index'))


@app.route('/project/<project_id>/delete', methods=['POST'])
@admin_required
def delete_project(project_id):
    """Delete a project and optionally related resources"""
    try:
        # Get project
        project = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        if not project:
            flash('Project not found', 'error')
            return redirect(url_for('index'))
        
        # Check for running jobs (project_id is the partition key, so query directly)
        jobs_response = analysis_jobs_table.query(
            KeyConditionExpression='project_id = :pid',
            ExpressionAttributeValues={':pid': project_id}
        )
        all_jobs = jobs_response.get('Items', [])
        running_jobs = [j for j in all_jobs if j.get('status') in ['queued', 'running']]
        
        if running_jobs:
            flash(f'Cannot delete project with {len(running_jobs)} running job(s). Please cancel or wait for jobs to complete.', 'error')
            return redirect(url_for('project_detail', project_id=project_id))
        
        # Get all samples for this project
        samples_response = samples_table.query(
            KeyConditionExpression='project_id = :pid',
            ExpressionAttributeValues={':pid': project_id}
        )
        samples = samples_response.get('Items', [])
        
        # Delete all samples
        for sample in samples:
            try:
                samples_table.delete_item(
                    Key={'project_id': project_id, 'sample_id': sample['sample_id']}
                )
            except Exception as e:
                logger.warning(f"Error deleting sample {sample['sample_id']}: {str(e)}")
        
        # Delete all jobs
        for job in all_jobs:
            try:
                analysis_jobs_table.delete_item(
                    Key={
                        'project_id': project_id,
                        'submitted_at_job_id': job['submitted_at_job_id']
                    }
                )
            except Exception as e:
                logger.warning(f"Error deleting job {job.get('job_id')}: {str(e)}")
        
        # Delete S3 files in uploads bucket
        upload_prefix = f"{project_id}/"
        deleted_files = 0
        try:
            paginator = s3_client.get_paginator('list_objects_v2')
            pages = paginator.paginate(Bucket=UPLOADS_BUCKET, Prefix=upload_prefix)
            for page in pages:
                if 'Contents' in page:
                    objects = [{'Key': obj['Key']} for obj in page['Contents']]
                    if objects:
                        s3_client.delete_objects(
                            Bucket=UPLOADS_BUCKET,
                            Delete={'Objects': objects}
                        )
                        deleted_files += len(objects)
        except Exception as e:
            logger.warning(f"Error deleting S3 uploads: {str(e)}")
        
        # Delete S3 files in results bucket (if any analysis results exist)
        results_prefix = f"{project_id}/"
        deleted_results = 0
        try:
            paginator = s3_client.get_paginator('list_objects_v2')
            pages = paginator.paginate(Bucket=RESULTS_BUCKET, Prefix=results_prefix)
            for page in pages:
                if 'Contents' in page:
                    objects = [{'Key': obj['Key']} for obj in page['Contents']]
                    if objects:
                        s3_client.delete_objects(
                            Bucket=RESULTS_BUCKET,
                            Delete={'Objects': objects}
                        )
                        deleted_results += len(objects)
        except Exception as e:
            logger.warning(f"Error deleting S3 results: {str(e)}")
        
        # Delete project
        projects_table.delete_item(Key={'project_id': project_id})
        
        # Log audit
        log_audit('delete_project', {
            'project_id': project_id,
            'project_name': project.get('project_name', ''),
            'samples_deleted': len(samples),
            'jobs_deleted': len(all_jobs),
            's3_files_deleted': deleted_files,
            's3_results_deleted': deleted_results
        }, 'project', project_id)
        
        flash(f'Project "{project.get("project_name", project_id)}" deleted successfully. '
              f'Removed {len(samples)} samples, {len(all_jobs)} jobs, and {deleted_files + deleted_results} S3 files.', 
              'success')
        return redirect(url_for('index'))
    
    except Exception as e:
        logger.error(f"Error deleting project: {str(e)}")
        flash(f'Error deleting project: {str(e)}', 'error')
        return redirect(url_for('project_detail', project_id=project_id))


@app.route('/project/<project_id>/register-sample', methods=['GET', 'POST'])
@login_required
def register_sample(project_id):
    """Register a new sample"""
    if request.method == 'GET':
        # Get project
        project = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        if not project:
            flash('Project not found', 'error')
            return redirect(url_for('index'))
        
        # List available FASTQ files
        upload_path = f"{project_id}/input/"
        try:
            s3_objects = s3_client.list_objects_v2(
                Bucket=UPLOADS_BUCKET,
                Prefix=upload_path
            )
            fastq_files = [obj['Key'] for obj in s3_objects.get('Contents', []) 
                          if obj['Key'].endswith('.fastq.gz')]
        except ClientError:
            fastq_files = []
        
        return render_template('register_sample.html', 
                             project=project, 
                             fastq_files=fastq_files)
    
    # POST - Register sample
    try:
        sample_name = request.form.get('sample_name', '').strip()
        r1_fastq_path = request.form.get('r1_fastq_path', '').strip()
        r2_fastq_path = request.form.get('r2_fastq_path', '').strip() or None
        metadata_json = request.form.get('metadata', '{}')
        
        if not sample_name or not r1_fastq_path:
            flash('Sample name and R1 FASTQ are required', 'error')
            return redirect(url_for('register_sample', project_id=project_id))
        
        # Validate R1 path exists in S3
        try:
            s3_client.head_object(Bucket=UPLOADS_BUCKET, Key=r1_fastq_path)
        except ClientError:
            flash('R1 FASTQ file not found in S3', 'error')
            return redirect(url_for('register_sample', project_id=project_id))
        
        # Validate R2 if provided
        if r2_fastq_path:
            try:
                s3_client.head_object(Bucket=UPLOADS_BUCKET, Key=r2_fastq_path)
            except ClientError:
                flash('R2 FASTQ file not found in S3', 'error')
                return redirect(url_for('register_sample', project_id=project_id))
        
        # Parse metadata
        try:
            metadata = json.loads(metadata_json) if metadata_json else {}
        except json.JSONDecodeError:
            metadata = {}
        
        # Generate sample ID
        sample_id = generate_sample_id(project_id, sample_name)
        
        # Create sample record (composite key: project_id + sample_id)
        sample = {
            'project_id': project_id,  # Partition key
            'sample_id': sample_id,     # Sort key
            'sample_name': sample_name,
            'r1_fastq_path': r1_fastq_path,
            'r2_fastq_path': r2_fastq_path,
            'registered_at': datetime.utcnow().isoformat(),
            'registered_by': get_current_user().get('username', 'unknown') if is_authenticated() else 'unknown',
            'status': 'registered',
            'metadata': metadata
        }
        
        samples_table.put_item(Item=sample)
        
        log_audit('register_sample', {'sample_id': sample_id, 'sample_name': sample_name, 
                                     'project_id': project_id}, 'sample', sample_id)
        
        flash(f'Sample {sample_name} registered successfully', 'success')
        return redirect(url_for('sample_detail', sample_id=sample_id))
    
    except Exception as e:
        flash(f'Error registering sample: {str(e)}', 'error')
        return redirect(url_for('register_sample', project_id=project_id))


@app.route('/sample/<sample_id>')
@login_required
def sample_detail(sample_id):
    """Sample detail page"""
    try:
        # Get sample using GSI (since we only have sample_id, not project_id)
        samples_response = samples_table.query(
            IndexName='sample_id-index',
            KeyConditionExpression='sample_id = :sid',
            ExpressionAttributeValues={':sid': sample_id}
        )
        samples = samples_response.get('Items', [])
        if not samples:
            flash('Sample not found', 'error')
            return redirect(url_for('index'))
        
        sample = samples[0]  # Get first (should be only one)
        project_id = sample['project_id']
        
        # Normalize metadata if it's a string (should be dict)
        if 'metadata' in sample:
            if isinstance(sample['metadata'], str):
                try:
                    sample['metadata'] = json.loads(sample['metadata'])
                except (json.JSONDecodeError, TypeError):
                    sample['metadata'] = {}
            elif not isinstance(sample['metadata'], dict):
                sample['metadata'] = {}
        else:
            sample['metadata'] = {}
        
        # Get project
        project = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        
        # Get analysis jobs for this sample (sorted newest-first)
        project_id_sample_id = f"{project_id}#{sample_id}"
        jobs_response = analysis_jobs_table.query(
            IndexName='sample-jobs-index',
            KeyConditionExpression='project_id_sample_id = :pidsid',
            ExpressionAttributeValues={':pidsid': project_id_sample_id},
            ScanIndexForward=False  # Descending order (newest first)
        )
        jobs = jobs_response.get('Items', [])
        
        # Normalize job data to prevent template errors
        for job in jobs:
            # Ensure s3_results_path is a string, not None
            if 's3_results_path' not in job or job.get('s3_results_path') is None:
                job['s3_results_path'] = 'N/A'
            if job.get('analysis_id'):
                job['logs_s3_path'] = f"s3://{RESULTS_BUCKET}/{job['analysis_id']}/logs/"
            if job.get('batch_job_id'):
                try:
                    batch_job = batch_client.describe_jobs(jobs=[job['batch_job_id']])
                    if batch_job.get('jobs'):
                        batch_details = batch_job['jobs'][0]
                        batch_status = batch_details.get('status')
                        job['batch_status_raw'] = batch_status
                        job['batch_status_reason'] = get_batch_failure_reason(batch_details)
                        new_status = merge_status_with_batch(
                            job.get('status'),
                            batch_status,
                            error_message=job.get('error_message'),
                            batch_job=batch_details
                        )
                        if new_status != job.get('status'):
                            analysis_jobs_table.update_item(
                                Key={
                                    'project_id': job['project_id'],
                                    'submitted_at_job_id': job['submitted_at_job_id']
                                },
                                UpdateExpression='SET #status = :status REMOVE cancel_requested, cancel_requested_at',
                                ExpressionAttributeNames={'#status': 'status'},
                                ExpressionAttributeValues={':status': new_status}
                            )
                            job['status'] = new_status
                except Exception:
                    pass
            # Normalize parameters if present
            if 'parameters' in job and isinstance(job['parameters'], str):
                try:
                    job['parameters'] = json.loads(job['parameters'])
                except (json.JSONDecodeError, TypeError):
                    job['parameters'] = {}
            normalize_failed_step_progress(job)
        
        # Build job relationships for visual indicators
        job_relationships = build_job_relationships(jobs)
        
        return render_template('sample_detail.html', 
                             sample=sample, 
                             project=project,
                             jobs=jobs,
                             job_relationships=job_relationships)
    except Exception as e:
        flash(f'Error loading sample: {str(e)}', 'error')
        return redirect(url_for('index'))


@app.route('/sample/<sample_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_sample(sample_id):
    """Edit sample"""
    # Get sample using GSI
    samples_response = samples_table.query(
        IndexName='sample_id-index',
        KeyConditionExpression='sample_id = :sid',
        ExpressionAttributeValues={':sid': sample_id}
    )
    samples = samples_response.get('Items', [])
    if not samples:
        flash('Sample not found', 'error')
        return redirect(url_for('index'))
    
    sample = samples[0]
    project_id = sample['project_id']
    
    if request.method == 'GET':
        project = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        return render_template('edit_sample.html', sample=sample, project=project)
    
    # POST - Update sample
    try:
        sample_name = request.form.get('sample_name', '').strip()
        r1_fastq_path = request.form.get('r1_fastq_path', '').strip()
        r2_fastq_path = request.form.get('r2_fastq_path', '').strip() or None
        metadata_json = request.form.get('metadata', '{}')
        
        if not sample_name or not r1_fastq_path:
            flash('Sample name and R1 FASTQ are required', 'error')
            return redirect(url_for('edit_sample', sample_id=sample_id))
        
        # Parse metadata
        try:
            metadata = json.loads(metadata_json) if metadata_json else {}
        except json.JSONDecodeError:
            metadata = {}
        
        # Update sample (need both project_id and sample_id for composite key)
        samples_table.update_item(
            Key={'project_id': project_id, 'sample_id': sample_id},
            UpdateExpression='SET sample_name = :sn, r1_fastq_path = :r1, r2_fastq_path = :r2, metadata = :meta',
            ExpressionAttributeValues={
                ':sn': sample_name,
                ':r1': r1_fastq_path,
                ':r2': r2_fastq_path,
                ':meta': metadata
            }
        )
        
        log_audit('edit_sample', {'sample_id': sample_id, 'project_id': project_id}, 
                 'sample', sample_id)
        
        flash('Sample updated successfully', 'success')
        return redirect(url_for('sample_detail', sample_id=sample_id))
    
    except Exception as e:
        flash(f'Error updating sample: {str(e)}', 'error')
        return redirect(url_for('edit_sample', sample_id=sample_id))


@app.route('/sample/<sample_id>/delete', methods=['POST'])
@login_required
def delete_sample(sample_id):
    """Delete sample"""
    try:
        # Get sample using GSI to find project_id
        samples_response = samples_table.query(
            IndexName='sample_id-index',
            KeyConditionExpression='sample_id = :sid',
            ExpressionAttributeValues={':sid': sample_id}
        )
        samples = samples_response.get('Items', [])
        if not samples:
            flash('Sample not found', 'error')
            return redirect(url_for('index'))
        
        sample = samples[0]
        project_id = sample['project_id']
        
        # Check if there are running jobs
        project_id_sample_id = f"{project_id}#{sample_id}"
        jobs_response = analysis_jobs_table.query(
            IndexName='sample-jobs-index',
            KeyConditionExpression='project_id_sample_id = :pidsid',
            ExpressionAttributeValues={':pidsid': project_id_sample_id}
        )
        running_jobs = [j for j in jobs_response.get('Items', []) 
                       if j.get('status') in ['queued', 'running']]
        
        if running_jobs:
            flash('Cannot delete sample with running jobs', 'error')
            return redirect(url_for('sample_detail', sample_id=sample_id))
        
        # Delete sample (need both keys for composite key)
        samples_table.delete_item(Key={'project_id': project_id, 'sample_id': sample_id})
        
        log_audit('delete_sample', {'sample_id': sample_id, 'project_id': project_id}, 
                 'sample', sample_id)
        
        flash('Sample deleted successfully', 'success')
        return redirect(url_for('project_detail', project_id=project_id))
    
    except Exception as e:
        flash(f'Error deleting sample: {str(e)}', 'error')
        return redirect(url_for('sample_detail', sample_id=sample_id))


@app.route('/sample/<sample_id>/launch-analysis', methods=['GET', 'POST'])
@login_required
def launch_analysis(sample_id):
    """Launch analysis for a sample"""
    # Get sample using GSI
    samples_response = samples_table.query(
        IndexName='sample_id-index',
        KeyConditionExpression='sample_id = :sid',
        ExpressionAttributeValues={':sid': sample_id}
    )
    samples = samples_response.get('Items', [])
    if not samples:
        flash('Sample not found', 'error')
        return redirect(url_for('index'))
    
    sample = samples[0]
    project_id = sample['project_id']
    
    if request.method == 'GET':
        project = projects_table.get_item(Key={'project_id': project_id}).get('Item')
        
        # Get previous run number
        project_id_sample_id = f"{project_id}#{sample_id}"
        jobs_response = analysis_jobs_table.query(
            IndexName='sample-jobs-index',
            KeyConditionExpression='project_id_sample_id = :pidsid',
            ExpressionAttributeValues={':pidsid': project_id_sample_id}
        )
        previous_runs = len(jobs_response.get('Items', []))
        next_run_number = previous_runs + 1
        
        # Get default parameters as JSON string for display
        default_params_json = json.dumps(DEFAULT_ANALYSIS_PARAMETERS, indent=2)
        
        default_job_definition = (
            ANALYSIS_JOB_DEFINITION_OPTIONS[0]['name']
            if ANALYSIS_JOB_DEFINITION_OPTIONS
            else BATCH_JOB_DEFINITION
        )
        
        return render_template('launch_analysis.html', 
                             sample=sample, 
                             project=project,
                             next_run_number=next_run_number,
                             default_parameters=default_params_json,
                             job_definition_options=ANALYSIS_JOB_DEFINITION_OPTIONS,
                             default_job_definition=default_job_definition,
                             job_definition_limits=get_job_definition_limits_for_templates())
    
    # POST - Launch analysis
    try:
        # Get analysis parameters
        analysis_params_json = request.form.get('parameters', '{}')
        try:
            # Start with defaults and merge user-provided parameters
            analysis_params = DEFAULT_ANALYSIS_PARAMETERS.copy()
            if analysis_params_json and analysis_params_json.strip():
                user_params = json.loads(analysis_params_json)
                analysis_params.update(user_params)  # User params override defaults
        except json.JSONDecodeError:
            flash('Invalid JSON in parameters. Using default parameters.', 'warning')
            analysis_params = DEFAULT_ANALYSIS_PARAMETERS.copy()
        
        selected_job_definition = request.form.get('job_definition', '').strip()
        allowed_job_definitions = {
            option['name'] for option in ANALYSIS_JOB_DEFINITION_OPTIONS
        }
        if selected_job_definition not in allowed_job_definitions:
            selected_job_definition = BATCH_JOB_DEFINITION

        selected_job_queue = BATCH_QUEUE_NAME
        for option in ANALYSIS_JOB_DEFINITION_OPTIONS:
            if option.get('name') == selected_job_definition:
                selected_job_queue = option.get('job_queue', BATCH_QUEUE_NAME)
                break

        vcpus, mem_mb = get_compute_limits_for_job_definition_name(selected_job_definition)
        param_errors = validate_analysis_params_vs_compute(analysis_params, vcpus, mem_mb)
        param_errors.extend(
            validate_job_definition_vs_queue_capacity(selected_job_definition, selected_job_queue)
        )
        if param_errors:
            flash('Cannot submit: ' + ' '.join(param_errors), 'error')
            return redirect(url_for('launch_analysis', sample_id=sample_id))

        # Generate analysis ID and job ID
        analysis_id = generate_analysis_id()
        job_id = str(uuid.uuid4())
        
        # Get previous run number
        project_id_sample_id = f"{project_id}#{sample_id}"
        jobs_response = analysis_jobs_table.query(
            IndexName='sample-jobs-index',
            KeyConditionExpression='project_id_sample_id = :pidsid',
            ExpressionAttributeValues={':pidsid': project_id_sample_id}
        )
        previous_runs = len(jobs_response.get('Items', []))
        run_number = previous_runs + 1
        
        # Define S3 paths
        inputs_path = f"{analysis_id}/inputs/"
        results_path = f"{analysis_id}/results/{sample_id}/run_{run_number}/"

        # Define input destinations; the S3 copy happens in background.
        r1_dest = f"{inputs_path}{sample_id}_R1.fastq.gz"
        r2_dest = None
        if sample.get('r2_fastq_path'):
            r2_dest = f"{inputs_path}{sample_id}_R2.fastq.gz"
        
        # Create job record in DynamoDB
        submitted_at = datetime.utcnow().isoformat()
        submitted_at_job_id = f"{submitted_at}#{job_id}"
        project_id_sample_id = f"{project_id}#{sample_id}"
        
        # Initialize step progress (4 steps: Trinity, RSEM, BLAST, id_chains+summarise)
        step_progress = {
            'total_steps': 4,
            'completed_steps': 0,
            'current_step': 1,
            'steps': {
                'step1': {'status': 'pending'},
                'step2': {'status': 'pending'},
                'step3': {'status': 'pending'},
                'step4': {'status': 'pending'}
            }
        }
        
        # Convert floats to Decimals for DynamoDB compatibility
        analysis_params_decimal = convert_floats_to_decimals(analysis_params)
        
        job_record = {
            'project_id': project_id,
            'submitted_at_job_id': submitted_at_job_id,
            'project_id_sample_id': project_id_sample_id,
            'job_id': job_id,
            'analysis_id': analysis_id,
            'sample_id': sample_id,
            'status': 'submitting',
            'submitted_at': submitted_at,
            'run_number': run_number,
            's3_results_path': f"s3://{RESULTS_BUCKET}/{results_path}",
            'parameters': analysis_params_decimal,
            'step_progress': step_progress,
            'job_definition': selected_job_definition,
        }
        analysis_jobs_table.put_item(Item=job_record)
        
        # Submit job to AWS Batch (async to avoid blocking the request)
        job_name = f"analysis-{analysis_id}-{sample_id}-run{run_number}"
        
        # Prepare environment variables
        env_vars = [
            {'name': 'SAMPLE_ID', 'value': sample_id},
            {'name': 'R1_FASTQ_PATH', 'value': f"s3://{RESULTS_BUCKET}/{r1_dest}"},
            {'name': 'ANALYSIS_ID', 'value': analysis_id},
            {'name': 'RESULTS_S3_PATH', 'value': f"s3://{RESULTS_BUCKET}/{results_path}"},
            {'name': 'INPUTS_S3_PATH', 'value': f"s3://{RESULTS_BUCKET}/{inputs_path}"},
            {'name': 'JOB_ID', 'value': job_id},
            {'name': 'PROJECT_ID', 'value': project_id},
            {'name': 'SUBMITTED_AT_JOB_ID', 'value': submitted_at_job_id},
            {'name': 'ANALYSIS_JOBS_TABLE', 'value': ANALYSIS_JOBS_TABLE},
            {'name': 'SAMPLES_TABLE', 'value': SAMPLES_TABLE},
            {'name': 'ANALYSIS_PARAMETERS', 'value': json.dumps(analysis_params)}  # Always pass parameters
        ]
        
        if r2_dest:
            env_vars.append({'name': 'R2_FASTQ_PATH', 'value': f"s3://{RESULTS_BUCKET}/{r2_dest}"})

        audit_actor = get_current_user()

        def _submit_batch_job_background():
            try:
                # Copy FASTQ files to inputs folder (needed before Batch starts).
                local_s3_client = boto3.client('s3', region_name=AWS_REGION)
                local_s3_client.copy_object(
                    CopySource={'Bucket': UPLOADS_BUCKET, 'Key': sample['r1_fastq_path']},
                    Bucket=RESULTS_BUCKET,
                    Key=r1_dest,
                )
                if r2_dest:
                    local_s3_client.copy_object(
                        CopySource={'Bucket': UPLOADS_BUCKET, 'Key': sample['r2_fastq_path']},
                        Bucket=RESULTS_BUCKET,
                        Key=r2_dest,
                    )

                # Create a local client for better thread-safety.
                local_batch_client = boto3.client('batch', region_name=AWS_REGION)
                batch_response = local_batch_client.submit_job(
                    jobName=job_name,
                    jobQueue=selected_job_queue,
                    jobDefinition=selected_job_definition,
                    containerOverrides={
                        'environment': env_vars
                    }
                )
                
                # Update job record with Batch job ID and move out of "submitting".
                analysis_jobs_table.update_item(
                    Key={'project_id': project_id, 'submitted_at_job_id': submitted_at_job_id},
                    UpdateExpression='SET batch_job_id = :bid, #status = :status',
                    ExpressionAttributeNames={'#status': 'status'},
                    ExpressionAttributeValues={':bid': batch_response['jobId'], ':status': 'queued'}
                )
                
                log_audit(
                    'launch_analysis',
                    {
                        'job_id': job_id,
                        'analysis_id': analysis_id,
                        'sample_id': sample_id,
                        'project_id': project_id,
                        'run_number': run_number,
                    },
                    'job',
                    job_id,
                    actor=audit_actor,
                )
            except Exception as bg_err:
                logger.error(
                    f'Background submit_job failed for job_id={job_id}: {str(bg_err)}',
                    exc_info=True,
                )
                try:
                    analysis_jobs_table.update_item(
                        Key={'project_id': project_id, 'submitted_at_job_id': submitted_at_job_id},
                        UpdateExpression='SET #status = :status, error_message = :msg',
                        ExpressionAttributeNames={'#status': 'status'},
                        ExpressionAttributeValues={
                            ':status': 'failed',
                            ':msg': str(bg_err)[:1000],
                        },
                    )
                except Exception:
                    # If we cannot update the job record, there's nothing else to do here.
                    pass

        threading.Thread(target=_submit_batch_job_background, daemon=True).start()
        
        # Update sample status (need both keys for composite key)
        samples_table.update_item(
            Key={'project_id': project_id, 'sample_id': sample_id},
            UpdateExpression='SET #status = :status',
            ExpressionAttributeNames={'#status': 'status'},
            ExpressionAttributeValues={':status': 'analysis_running'}
        )
        
        flash('Analysis job submitted successfully. Status: submitting.', 'success')
        return redirect(url_for('sample_detail', sample_id=sample_id))
    
    except Exception as e:
        flash(f'Error launching analysis: {str(e)}', 'error')
        return redirect(url_for('launch_analysis', sample_id=sample_id))


def build_job_relationships(jobs):
    """
    Build parent-child relationship information for jobs.
    Returns a dict mapping job_id to relationship info.
    """
    relationships = {}
    
    # Create a lookup by analysis_id and run_number for quick access
    job_lookup = {}
    for job in jobs:
        key = f"{job['analysis_id']}#{job['run_number']}"
        job_lookup[key] = job
    
    # Build relationship info for each job
    for job in jobs:
        job_id = job['job_id']
        relationships[job_id] = {
            'is_rerun': False,
            'parent_analysis_id': None,
            'parent_run_number': None,
            'start_from_step': None,
            'rerun_depth': 0,
            'ancestors': []  # List of ancestor analysis IDs
        }
        
        # Check if this is a re-run
        if 'rerun_from' in job:
            rerun_info = job['rerun_from']
            relationships[job_id]['is_rerun'] = True
            relationships[job_id]['parent_analysis_id'] = rerun_info.get('original_analysis_id')
            relationships[job_id]['parent_run_number'] = rerun_info.get('original_run_number')
            relationships[job_id]['start_from_step'] = rerun_info.get('start_from_step')
            
            # Calculate rerun depth by tracing back
            current_job = job
            depth = 0
            ancestors = []
            max_depth = 10
            
            while 'rerun_from' in current_job and depth < max_depth:
                parent_analysis_id = current_job['rerun_from']['original_analysis_id']
                parent_run_number = current_job['rerun_from']['original_run_number']
                ancestors.append({
                    'analysis_id': parent_analysis_id,
                    'run_number': parent_run_number
                })
                depth += 1
                
                # Try to find parent job in the current list
                parent_key = f"{parent_analysis_id}#{parent_run_number}"
                if parent_key in job_lookup:
                    current_job = job_lookup[parent_key]
                else:
                    break
            
            relationships[job_id]['rerun_depth'] = depth
            relationships[job_id]['ancestors'] = ancestors
    
    return relationships


def normalize_failed_step_progress(job):
    """If a job failed, do not keep any step marked as running."""
    if job.get('status') != 'failed':
        return
    progress = job.get('step_progress')
    if not isinstance(progress, dict):
        return
    steps = progress.get('steps')
    if not isinstance(steps, dict):
        return
    for step_info in steps.values():
        if isinstance(step_info, dict) and step_info.get('status') == 'running':
            step_info['status'] = 'failed'
            progress['current_step'] = None
            break


def is_batch_retry_in_progress(batch_job):
    """Heuristic: Batch has a failed attempt and can still retry."""
    if not isinstance(batch_job, dict):
        return False

    status = (batch_job.get('status') or '').upper()
    if status not in {'SUBMITTED', 'PENDING', 'RUNNABLE', 'RUNNING'}:
        return False

    retry_attempts = (batch_job.get('retryStrategy') or {}).get('attempts', 1)
    try:
        retry_attempts = int(retry_attempts)
    except (TypeError, ValueError):
        retry_attempts = 1

    attempts = batch_job.get('attempts') or []
    if retry_attempts <= 1 or not attempts:
        return False

    failed_attempts = 0
    for attempt in attempts:
        if not isinstance(attempt, dict):
            continue
        container = attempt.get('container') or {}
        exit_code = container.get('exitCode')
        reason = (
            str(attempt.get('statusReason') or '') + ' ' +
            str(container.get('reason') or '')
        ).lower()
        if (isinstance(exit_code, int) and exit_code != 0) or any(
            token in reason for token in ('fail', 'error', 'terminated', 'killed')
        ):
            failed_attempts += 1

    return failed_attempts > 0 and len(attempts) < retry_attempts


def get_batch_failure_reason(batch_job):
    """Extract the most useful failure reason from an AWS Batch job payload."""
    if not isinstance(batch_job, dict):
        return None

    attempts = batch_job.get('attempts') or []
    last_attempt = attempts[-1] if attempts else {}
    last_container = last_attempt.get('container') or {}
    container = batch_job.get('container') or {}

    for value in (
        batch_job.get('statusReason'),
        last_attempt.get('statusReason'),
        last_container.get('reason'),
        container.get('reason'),
    ):
        text = str(value or '').strip()
        if text:
            return text
    return None


def merge_status_with_batch(current_status, batch_status, error_message=None, batch_job=None):
    """Map AWS Batch status while preventing incorrect status oscillations."""
    status_map = {
        'SUBMITTED': 'submitting',
        'PENDING': 'submitting',
        'RUNNABLE': 'submitting',
        'STARTING': 'running',
        'RUNNING': 'running',
        'SUCCEEDED': 'succeeded',
        'FAILED': 'failed'
    }
    mapped = status_map.get(batch_status, current_status)
    terminal_statuses = {'failed', 'succeeded', 'cancelled'}
    non_terminal_statuses = {'submitting', 'queued', 'running'}

    # Never downgrade succeeded/cancelled back to active states.
    if current_status in {'succeeded', 'cancelled'} and mapped in non_terminal_statuses:
        return current_status

    # Failed -> active states: trust live Batch when it reports pre-run queueing,
    # otherwise require explicit retry signal for running transitions.
    if current_status == 'failed' and mapped in non_terminal_statuses:
        if mapped == 'submitting':
            return 'submitting'
        if str(batch_status).upper() in {'STARTING', 'RUNNING'}:
            return 'running'
        if is_batch_retry_in_progress(batch_job):
            return mapped
        # Keep failed when Batch non-terminal state is stale/noisy.
        return 'failed'

    # Keep existing guard for other terminal states.
    if current_status in terminal_statuses and mapped in non_terminal_statuses:
        return current_status

    # If we already captured an error message and Batch is still non-terminal,
    # do not flip to success-like states by mistake (handled above for retries).
    if error_message and mapped in non_terminal_statuses and current_status == 'failed':
        return 'failed'

    return mapped


def get_max_rerun_step(job, total_steps=4):
    """
    Maximum step user can start from when re-running.
    Rule: allow up to last consecutively completed step from step1.
    If nothing completed, only step1 is allowed.
    """
    progress = job.get('step_progress', {})
    steps = progress.get('steps', {}) if isinstance(progress, dict) else {}
    completed_count = 0
    for i in range(1, total_steps + 1):
        step_info = steps.get(f'step{i}', {})
        if isinstance(step_info, dict) and step_info.get('status') == 'completed':
            completed_count += 1
        else:
            break
    return max(1, completed_count)


def analysis_params_use_profile(params):
    """
    True if parameters select the vectorlabs profile pipeline.

    Mirrors analysis-pipeline/batch_main.py logic so UI and re-run behavior
    stay consistent. Profile runs do not support 'start from step' yet.
    """
    if not params or not isinstance(params, dict):
        return False
    profile_mode_raw = params.get('profile_mode', 'none')
    if isinstance(profile_mode_raw, bool):
        return bool(profile_mode_raw)
    profile_mode_str = str(profile_mode_raw).strip()
    profile_mode_lower = profile_mode_str.lower()
    if profile_mode_lower in ('', 'none', 'off', 'false', '0'):
        return False
    if profile_mode_lower in ('profile', 'on', 'true', '1'):
        return True
    if profile_mode_str in {'Pt', 'P1', 'P2', 'P3', 'P4', 'PC'}:
        return True
    # Unknown non-empty string -> treat as profile enabled (batch_main compat)
    return True


def _job_parameters_dict(job):
    """Return a job's parameters as a dict when possible."""
    if not job or not isinstance(job, dict):
        return {}
    params = job.get('parameters', {})
    if isinstance(params, dict):
        return params
    if isinstance(params, str):
        try:
            parsed = json.loads(params)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def step_label_for_job(job, step_name):
    """Return a human-readable step label for standard or profile runs."""
    profile_labels = {
        'step1': 'Read filtering (BLASTX)',
        'step2': 'Profile resampling',
        'step3': 'Iterative assembly/quantification',
        'step4': 'Coalesce results',
    }
    standard_labels = {
        'step1': 'Trinity',
        'step2': 'RSEM',
        'step3': 'BLAST filter',
        'step4': 'Chains + Summary',
    }
    params = _job_parameters_dict(job)
    labels = profile_labels if analysis_params_use_profile(params) else standard_labels
    return labels.get(step_name, step_name)


def progress_unit_for_job(job):
    """Return 'stages' for profile runs and 'steps' otherwise."""
    params = _job_parameters_dict(job)
    return 'stages' if analysis_params_use_profile(params) else 'steps'


def ordered_progress_steps(job):
    """Return ordered step entries with UI-stable labels and statuses."""
    progress = job.get('step_progress', {}) if isinstance(job, dict) else {}
    if not isinstance(progress, dict):
        return []

    steps = progress.get('steps', {})
    if not isinstance(steps, dict):
        steps = {}

    try:
        total_steps = int(progress.get('total_steps', 0) or 0)
    except (TypeError, ValueError):
        total_steps = 0
    try:
        completed_steps = int(progress.get('completed_steps', 0) or 0)
    except (TypeError, ValueError):
        completed_steps = 0
    try:
        current_step = int(progress.get('current_step')) if progress.get('current_step') is not None else None
    except (TypeError, ValueError):
        current_step = None

    items = []
    for i in range(1, total_steps + 1):
        step_name = f'step{i}'
        step_info = steps.get(step_name, {})
        raw_status = step_info.get('status') if isinstance(step_info, dict) else None

        if raw_status == 'failed':
            status = 'failed'
        elif raw_status == 'completed' or i <= completed_steps:
            status = 'completed'
        elif current_step == i:
            status = 'running'
        else:
            status = 'pending'

        items.append({
            'name': step_name,
            'label': step_label_for_job(job, step_name),
            'status': status,
        })
    return items


app.add_template_global(step_label_for_job)
app.add_template_global(progress_unit_for_job)
app.add_template_global(ordered_progress_steps)


@app.route('/jobs')
@login_required
def jobs_list():
    """List all analysis jobs"""
    try:
        status_filter = request.args.get('status', '')
        project_filter = request.args.get('project_id', '')
        
        if status_filter:
            jobs_response = analysis_jobs_table.query(
                IndexName='status-index',
                KeyConditionExpression='#status = :status',
                ExpressionAttributeNames={'#status': 'status'},
                ExpressionAttributeValues={':status': status_filter},
                ScanIndexForward=False  # Descending order (newest first)
            )
            jobs = jobs_response.get('Items', [])
        elif project_filter:
            jobs_response = analysis_jobs_table.query(
                KeyConditionExpression='project_id = :pid',
                ExpressionAttributeValues={':pid': project_filter},
                ScanIndexForward=False  # Descending order (newest first)
            )
            jobs = jobs_response.get('Items', [])
        else:
            jobs_response = analysis_jobs_table.scan()
            jobs = jobs_response.get('Items', [])
            # Sort scan results in application (scan doesn't support ScanIndexForward)
            jobs = sorted(jobs, key=lambda x: x.get('submitted_at', ''), reverse=True)
        
        # Update job statuses from Batch
        for job in jobs:
            if job.get('analysis_id'):
                job['logs_s3_path'] = f"s3://{RESULTS_BUCKET}/{job['analysis_id']}/logs/"
            if job.get('batch_job_id'):
                try:
                    batch_job = batch_client.describe_jobs(jobs=[job['batch_job_id']])
                    if batch_job.get('jobs'):
                        batch_details = batch_job['jobs'][0]
                        batch_status = batch_details['status']
                        job['batch_status_raw'] = batch_status
                        job['batch_status_reason'] = get_batch_failure_reason(batch_details)
                        new_status = merge_status_with_batch(
                            job.get('status'),
                            batch_status,
                            error_message=job.get('error_message'),
                            batch_job=batch_details
                        )
                        if new_status != job.get('status'):
                            # Use primary key for update
                            analysis_jobs_table.update_item(
                                Key={
                                    'project_id': job['project_id'],
                                    'submitted_at_job_id': job['submitted_at_job_id']
                                },
                                UpdateExpression='SET #status = :status REMOVE cancel_requested, cancel_requested_at',
                                ExpressionAttributeNames={'#status': 'status'},
                                ExpressionAttributeValues={':status': new_status}
                            )
                            job['status'] = new_status
                except Exception:
                    pass
            normalize_failed_step_progress(job)
        
        # Build job relationships for visual indicators
        job_relationships = build_job_relationships(jobs)
        
        return render_template('jobs_list.html', jobs=jobs, job_relationships=job_relationships)
    except Exception as e:
        flash(f'Error loading jobs: {str(e)}', 'error')
        return render_template('jobs_list.html', jobs=[])


@app.route('/jobs/<job_id>/batch-logs')
@login_required
def view_batch_logs(job_id):
    """Fetch CloudWatch log stream content for a Batch job."""
    try:
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Job not found', 'error')
            return redirect(request.referrer or url_for('jobs_list'))
        
        job = jobs[0]
        batch_job_id = job.get('batch_job_id')
        if not batch_job_id:
            flash('Batch job ID not available', 'error')
            return redirect(request.referrer or url_for('jobs_list'))
        
        batch_job = batch_client.describe_jobs(jobs=[batch_job_id])
        if not batch_job.get('jobs'):
            flash('Batch job not found', 'error')
            return redirect(request.referrer or url_for('jobs_list'))
        
        log_stream = batch_job['jobs'][0].get('container', {}).get('logStreamName')
        if not log_stream:
            flash('No log stream available for this job yet', 'error')
            return redirect(request.referrer or url_for('jobs_list'))
        
        log_events = logs_client.get_log_events(
            logGroupName=BATCH_LOG_GROUP,
            logStreamName=log_stream,
            limit=200,
            startFromHead=True
        )
        lines = [event.get('message', '') for event in log_events.get('events', [])]
        return Response("\n".join(lines), mimetype='text/plain')
    except ClientError as e:
        flash(f'Error fetching log stream: {e.response["Error"].get("Message", str(e))}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))
    except Exception as e:
        flash(f'Error fetching log stream: {str(e)}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))


@app.route('/jobs/<job_id>/parameters')
@login_required
def view_job_parameters(job_id):
    """Show parameters used to submit a job (works for any status)."""
    try:
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Job not found', 'error')
            return redirect(request.referrer or url_for('jobs_list'))

        job = jobs[0]
        params = job.get('parameters', {})
        if isinstance(params, str):
            try:
                params = json.loads(params)
            except json.JSONDecodeError:
                params = {"raw_parameters": params}

        params_clean = convert_decimals_for_json(params) if params else {}
        params_json = json.dumps(params_clean, indent=2)

        return render_template(
            'job_parameters.html',
            job=job,
            parameters_json=params_json
        )
    except Exception as e:
        flash(f'Error loading job parameters: {str(e)}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))


@app.route('/jobs/<job_id>/s3-logs')
@login_required
def view_s3_logs(job_id):
    """Open a selected log file for a job in a new tab."""
    try:
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Job not found', 'error')
            return redirect(request.referrer or url_for('jobs_list'))

        job = jobs[0]
        analysis_id = job.get('analysis_id')
        if not analysis_id:
            flash('Analysis ID not available for this job', 'error')
            return redirect(request.referrer or url_for('jobs_list'))

        sample_id = job.get('sample_id')
        run_number = job.get('run_number')

        preferred_pipeline_keys = []
        if sample_id and run_number is not None:
            preferred_pipeline_keys.append(
                f'{analysis_id}/results/{sample_id}/run_{run_number}/logs/pipeline.log'
            )
        preferred_pipeline_keys.append(f'{analysis_id}/logs/pipeline.log')

        selected_key = request.args.get('key', '').strip()
        if selected_key:
            # Keep reads restricted to this analysis and logs paths.
            if not selected_key.startswith(f'{analysis_id}/') or '/logs/' not in selected_key:
                flash('Invalid log path requested', 'error')
                return redirect(request.referrer or url_for('jobs_list'))
            s3_obj = s3_client.get_object(
                Bucket=RESULTS_BUCKET,
                Key=selected_key
            )
        else:
            s3_obj = None
            for candidate_key in preferred_pipeline_keys:
                try:
                    s3_obj = s3_client.get_object(Bucket=RESULTS_BUCKET, Key=candidate_key)
                    break
                except ClientError as e:
                    error_code = e.response.get('Error', {}).get('Code', '')
                    if error_code not in ('NoSuchKey', '404'):
                        raise
            if s3_obj is None:
                flash('pipeline.log not found in expected log paths for this job yet', 'error')
                return redirect(request.referrer or url_for('jobs_list'))

        log_content = s3_obj['Body'].read().decode('utf-8', errors='replace')
        return Response(log_content, mimetype='text/plain')
    except ClientError as e:
        error_code = e.response.get('Error', {}).get('Code', '')
        if error_code in ('NoSuchKey', '404'):
            flash('Requested log file was not found in S3 for this job yet', 'error')
        else:
            flash(f'Error opening log file: {e.response["Error"].get("Message", str(e))}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))
    except Exception as e:
        flash(f'Error opening log file: {str(e)}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))


@app.route('/jobs/<job_id>/s3-log-files')
@login_required
def list_s3_log_files(job_id):
    """Return available S3 log files for a job as JSON."""
    try:
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            return jsonify({'error': 'Job not found'}), 404

        job = jobs[0]
        analysis_id = job.get('analysis_id')
        if not analysis_id:
            return jsonify({'error': 'Analysis ID not available for this job'}), 400

        sample_id = job.get('sample_id')
        run_number = job.get('run_number')

        search_prefixes = []
        if sample_id and run_number is not None:
            search_prefixes.append(f'{analysis_id}/results/{sample_id}/run_{run_number}/logs/')
        # Legacy / alternative path fallback
        search_prefixes.append(f'{analysis_id}/logs/')
        # Broad fallback for historical structures
        search_prefixes.append(f'{analysis_id}/')

        files = []
        seen_keys = set()
        paginator = s3_client.get_paginator('list_objects_v2')
        for prefix in search_prefixes:
            pages = paginator.paginate(Bucket=RESULTS_BUCKET, Prefix=prefix)
            for page in pages:
                for obj in page.get('Contents', []):
                    key = obj.get('Key', '')
                    if not key or key.endswith('/'):
                        continue
                    if '/logs/' not in key:
                        continue
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    log_relative_name = key.split('/logs/', 1)[1] if '/logs/' in key else key
                    files.append({
                        'key': key,
                        'name': log_relative_name,
                        'size': obj.get('Size', 0),
                        'last_modified': obj.get('LastModified').isoformat() if obj.get('LastModified') else ''
                    })

        files.sort(key=lambda x: x.get('last_modified', ''), reverse=True)
        return jsonify({'files': files})
    except ClientError as e:
        return jsonify({'error': f'Error listing S3 logs: {e.response["Error"].get("Message", str(e))}'}), 500
    except Exception as e:
        return jsonify({'error': f'Error listing S3 logs: {str(e)}'}), 500


@app.route('/analysis/<analysis_id>/sample/<sample_id>/run/<int:run_number>')
@login_required
def view_results(analysis_id, sample_id, run_number):
    """View analysis results"""
    try:
        # Get job
        jobs_response = analysis_jobs_table.scan(
            FilterExpression='analysis_id = :aid AND sample_id = :sid AND run_number = :rn',
            ExpressionAttributeValues={
                ':aid': analysis_id,
                ':sid': sample_id,
                ':rn': run_number
            }
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Job not found', 'error')
            return redirect(url_for('index'))
        
        job = jobs[0]
        if job.get('batch_job_id'):
            try:
                batch_job = batch_client.describe_jobs(jobs=[job['batch_job_id']])
                if batch_job.get('jobs'):
                    batch_details = batch_job['jobs'][0]
                    batch_status = batch_details.get('status')
                    job['batch_status_raw'] = batch_status
                    job['batch_status_reason'] = get_batch_failure_reason(batch_details)
                    new_status = merge_status_with_batch(
                        job.get('status'),
                        batch_status,
                        error_message=job.get('error_message'),
                        batch_job=batch_details
                    )
                    if new_status != job.get('status'):
                        analysis_jobs_table.update_item(
                            Key={
                                'project_id': job['project_id'],
                                'submitted_at_job_id': job['submitted_at_job_id']
                            },
                            UpdateExpression='SET #status = :status REMOVE cancel_requested, cancel_requested_at',
                            ExpressionAttributeNames={'#status': 'status'},
                            ExpressionAttributeValues={':status': new_status}
                        )
                        job['status'] = new_status
            except Exception:
                pass
        
        # Get sample using GSI (since we only have sample_id)
        samples_response = samples_table.query(
            IndexName='sample_id-index',
            KeyConditionExpression='sample_id = :sid',
            ExpressionAttributeValues={':sid': sample_id}
        )
        samples = samples_response.get('Items', [])
        if not samples:
            flash('Sample not found', 'error')
            return redirect(url_for('index'))
        sample = samples[0]
        
        # List result files in S3
        results_path = f"{analysis_id}/results/{sample_id}/run_{run_number}/"
        try:
            s3_objects = s3_client.list_objects_v2(
                Bucket=RESULTS_BUCKET,
                Prefix=results_path
            )
            result_files = s3_objects.get('Contents', [])
        except ClientError:
            result_files = []
        
        # Get job parameters for display (handle Decimal types from DynamoDB)
        job_params = job.get('parameters', {})
        if isinstance(job_params, str):
            try:
                job_params = json.loads(job_params)
            except json.JSONDecodeError:
                job_params = {}
        
        # Convert Decimal to float for JSON serialization
        def convert_decimals(obj):
            if isinstance(obj, Decimal):
                return decimal_to_json_number(obj)
            elif isinstance(obj, dict):
                return {k: convert_decimals(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [convert_decimals(item) for item in obj]
            return obj
        
        job_params_clean = convert_decimals(job_params)
        display_params_json = json.dumps(job_params_clean, indent=2) if job_params_clean else json.dumps({}, indent=2)
        max_rerun_step = get_max_rerun_step(job, total_steps=4)
        original_run_is_profile = analysis_params_use_profile(job_params_clean)
        default_job_definition = resolve_default_job_definition_for_results_page(job)
        
        return render_template('view_results.html', 
                             job=job, 
                             sample=sample,
                             result_files=result_files,
                             results_bucket=RESULTS_BUCKET,
                             results_path=results_path,
                             current_parameters=display_params_json,
                             default_parameters=json.dumps(DEFAULT_ANALYSIS_PARAMETERS, indent=2),
                             max_rerun_step=max_rerun_step,
                             original_run_is_profile=original_run_is_profile,
                             job_definition_options=ANALYSIS_JOB_DEFINITION_OPTIONS,
                             default_job_definition=default_job_definition,
                             job_definition_limits=get_job_definition_limits_for_templates())
    except Exception as e:
        flash(f'Error loading results: {str(e)}', 'error')
        return redirect(url_for('index'))


def build_step_analysis_map(original_job, start_from_step, total_steps=4):
    """
    Build a map of which analysis ID to use for each step's outputs.
    Traces back through re-run chain to find where each step was actually completed.
    
    Args:
        original_job: The job being re-run from
        start_from_step: Step number to start from (1-indexed)
        total_steps: Total number of steps in the pipeline
    
    Returns:
        dict: {step_num: {'analysis_id': str, 'run_number': str}}
    """
    step_analysis_map = {}

    # One canonical checkpoint output filename per step used to verify existence.
    step_checkpoint_filenames = {
        1: "{sample_id}_Trinity.fasta",
        2: "{sample_id}_rsem.genes.results.txt",
        3: "{sample_id}.BLSTfltd.Trinity.fasta",
        4: "{sample_id}_Results.txt",
    }

    def _to_run_number_str(value):
        if isinstance(value, Decimal):
            return str(int(value))
        if isinstance(value, float):
            return str(int(value))
        return str(value)

    def _get_parent_job(job):
        rerun_from = job.get('rerun_from') or {}
        parent_analysis_id = rerun_from.get('original_analysis_id')
        parent_run_number = rerun_from.get('original_run_number')
        if not parent_analysis_id or parent_run_number is None:
            return None

        parent_jobs = analysis_jobs_table.scan(
            FilterExpression='analysis_id = :aid AND run_number = :rn',
            ExpressionAttributeValues={
                ':aid': parent_analysis_id,
                ':rn': parent_run_number
            }
        ).get('Items', [])
        return parent_jobs[0] if parent_jobs else None

    def _build_ancestry(start_job, max_depth=10):
        ancestry = [start_job]
        seen = {start_job.get('analysis_id')}
        current = start_job
        for _ in range(max_depth):
            parent = _get_parent_job(current)
            if not parent:
                break
            parent_analysis_id = parent.get('analysis_id')
            if parent_analysis_id in seen:
                break
            ancestry.append(parent)
            seen.add(parent_analysis_id)
            current = parent
        return ancestry

    def _checkpoint_exists(job, step_num):
        analysis_id = job.get('analysis_id')
        sample_id = job.get('sample_id') or original_job.get('sample_id')
        run_number = job.get('run_number')
        filename_template = step_checkpoint_filenames.get(step_num)
        if not analysis_id or not sample_id or run_number is None or not filename_template:
            return False

        # Fast path: if checkpoint metadata exists for this step, trust it.
        step_progress = job.get('step_progress', {}) if isinstance(job.get('step_progress'), dict) else {}
        step_info = step_progress.get('steps', {}).get(f'step{step_num}', {}) if isinstance(step_progress.get('steps'), dict) else {}
        outputs = step_info.get('outputs') if isinstance(step_info, dict) else None
        if isinstance(outputs, list) and outputs:
            return True

        filename = filename_template.format(sample_id=sample_id)
        run_number_str = _to_run_number_str(run_number)
        key = f"{analysis_id}/results/{sample_id}/run_{run_number_str}/checkpoints/step{step_num}/{filename}"

        try:
            s3_client.head_object(Bucket=RESULTS_BUCKET, Key=key)
            return True
        except ClientError:
            return False

    ancestry = _build_ancestry(original_job)

    # For each step before start_from_step, choose the nearest ancestor that has checkpoint outputs.
    for step_num in range(1, start_from_step):
        selected_job = None
        for job in ancestry:
            if _checkpoint_exists(job, step_num):
                selected_job = job
                break

        if not selected_job:
            # Last resort fallback to oldest known ancestor.
            selected_job = ancestry[-1]
            logger.warning(
                f"Step {step_num} checkpoint not found in rerun ancestry; "
                f"falling back to oldest ancestor {selected_job.get('analysis_id')}"
            )
        else:
            logger.info(f"Using analysis {selected_job.get('analysis_id')} for step {step_num} checkpoint")

        step_analysis_map[step_num] = {
            'analysis_id': selected_job.get('analysis_id'),
            'run_number': _to_run_number_str(selected_job.get('run_number', original_job.get('run_number', '1')))
        }

    return step_analysis_map


@app.route('/analysis/<analysis_id>/sample/<sample_id>/run/<int:run_number>/rerun', methods=['POST'])
@login_required
def rerun_analysis(analysis_id, sample_id, run_number):
    """Re-run analysis from a specific step with custom parameters"""
    try:
        # Get original job to reuse some settings
        jobs_response = analysis_jobs_table.scan(
            FilterExpression='analysis_id = :aid AND sample_id = :sid AND run_number = :rn',
            ExpressionAttributeValues={
                ':aid': analysis_id,
                ':sid': sample_id,
                ':rn': run_number
            }
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Original job not found', 'error')
            return redirect(url_for('index'))
        
        original_job = jobs[0]
        project_id = original_job['project_id']
        
        # Get sample
        samples_response = samples_table.query(
            IndexName='sample_id-index',
            KeyConditionExpression='sample_id = :sid',
            ExpressionAttributeValues={':sid': sample_id}
        )
        samples = samples_response.get('Items', [])
        if not samples:
            flash('Sample not found', 'error')
            return redirect(url_for('index'))
        sample = samples[0]
        
        # Get form parameters
        selected_job_definition = request.form.get('job_definition', '').strip()
        allowed_job_definitions = {
            option['name'] for option in ANALYSIS_JOB_DEFINITION_OPTIONS
        }
        if selected_job_definition not in allowed_job_definitions:
            selected_job_definition = BATCH_JOB_DEFINITION

        selected_job_queue = BATCH_QUEUE_NAME
        for option in ANALYSIS_JOB_DEFINITION_OPTIONS:
            if option.get('name') == selected_job_definition:
                selected_job_queue = option.get('job_queue', BATCH_QUEUE_NAME)
                break

        custom_parameters_json = request.form.get('custom_parameters', '{}')
        try:
            # Start with defaults, then merge with user-provided parameters
            analysis_params = DEFAULT_ANALYSIS_PARAMETERS.copy()
            if custom_parameters_json and custom_parameters_json.strip():
                user_params = json.loads(custom_parameters_json)
                analysis_params.update(user_params)  # User params override defaults
        except json.JSONDecodeError as e:
            flash(f'Invalid JSON in parameters: {str(e)}. Using default parameters.', 'error')
            analysis_params = DEFAULT_ANALYSIS_PARAMETERS.copy()

        vcpus, mem_mb = get_compute_limits_for_job_definition_name(selected_job_definition)
        param_errors = validate_analysis_params_vs_compute(analysis_params, vcpus, mem_mb)
        param_errors.extend(
            validate_job_definition_vs_queue_capacity(selected_job_definition, selected_job_queue)
        )
        if param_errors:
            flash('Cannot submit: ' + ' '.join(param_errors), 'error')
            return redirect(url_for('view_results', analysis_id=analysis_id, sample_id=sample_id, run_number=run_number))
        
        # Profile reruns support only two entry points:
        # - 1: From scratch (filter_reads -> cut_fastq -> iterate_pipeline -> coalesce_results)
        # - 3: From iterate_pipeline (skip read filtering/resampling)
        if analysis_params_use_profile(analysis_params):
            start_from_step = int(request.form.get('start_from_step', 1))
            if start_from_step not in (1, 3):
                flash(
                    'Invalid start option for profile rerun. Choose "From scratch" or "From iterate_pipeline".',
                    'error',
                )
                return redirect(url_for('view_results', analysis_id=analysis_id, sample_id=sample_id, run_number=run_number))
        else:
            start_from_step = int(request.form.get('start_from_step', 1))
            max_rerun_step = get_max_rerun_step(original_job, total_steps=4)
            if start_from_step < 1 or start_from_step > max_rerun_step:
                flash(
                    f'Invalid start step. You can select from Step 1 to Step {max_rerun_step} for this run.',
                    'error',
                )
                return redirect(url_for('view_results', analysis_id=analysis_id, sample_id=sample_id, run_number=run_number))
        
        # Build step-to-analysis mapping (traces back through re-run chain)
        # This tells the pipeline which analysis ID to use for each step's outputs
        total_steps = original_job.get('step_progress', {}).get('total_steps', 4)
        step_analysis_map = build_step_analysis_map(original_job, start_from_step, total_steps)
        logger.info(f"Step analysis map for re-run from step {start_from_step}: {step_analysis_map}")
        
        # Generate new analysis ID and job ID for the re-run
        new_analysis_id = generate_analysis_id()
        job_id = str(uuid.uuid4())
        
        # Get next run number
        project_id_sample_id = f"{project_id}#{sample_id}"
        jobs_response = analysis_jobs_table.query(
            IndexName='sample-jobs-index',
            KeyConditionExpression='project_id_sample_id = :pidsid',
            ExpressionAttributeValues={':pidsid': project_id_sample_id}
        )
        previous_runs = len(jobs_response.get('Items', []))
        new_run_number = previous_runs + 1
        
        # Use the same S3 paths structure but with new analysis_id
        # This allows re-using checkpoints from the original run if needed
        inputs_path = f"{new_analysis_id}/inputs/"
        results_path = f"{new_analysis_id}/results/{sample_id}/run_{new_run_number}/"
        
        # Copy FASTQ files to inputs folder (always needed)
        r1_dest = f"{inputs_path}{sample_id}_R1.fastq.gz"
        
        r2_dest = None
        if sample.get('r2_fastq_path'):
            r2_dest = f"{inputs_path}{sample_id}_R2.fastq.gz"
        
        # Create job record in DynamoDB
        submitted_at = datetime.utcnow().isoformat()
        submitted_at_job_id = f"{submitted_at}#{job_id}"
        project_id_sample_id = f"{project_id}#{sample_id}"
        
        # Initialize step progress based on start_from_step (4 steps)
        initial_completed = start_from_step - 1
        step_progress = {
            'total_steps': 4,
            'completed_steps': initial_completed,
            'current_step': start_from_step if initial_completed < 4 else None,
            'steps': {
                'step1': {'status': 'completed' if start_from_step > 1 else 'pending'},
                'step2': {'status': 'completed' if start_from_step > 2 else 'pending'},
                'step3': {'status': 'completed' if start_from_step > 3 else 'pending'},
                'step4': {'status': 'pending'}
            }
        }
        
        # Convert floats to Decimals for DynamoDB compatibility
        analysis_params_decimal = convert_floats_to_decimals(analysis_params)
        
        job_record = {
            'project_id': project_id,
            'submitted_at_job_id': submitted_at_job_id,
            'project_id_sample_id': project_id_sample_id,
            'job_id': job_id,
            'analysis_id': new_analysis_id,
            'sample_id': sample_id,
            'status': 'submitting',
            'submitted_at': submitted_at,
            'run_number': new_run_number,
            's3_results_path': f"s3://{RESULTS_BUCKET}/{results_path}",
            'job_definition': selected_job_definition,
            'parameters': analysis_params_decimal,
            'step_progress': step_progress,
            'rerun_from': {
                'original_analysis_id': analysis_id,
                'original_run_number': run_number,
                'start_from_step': start_from_step
            }
        }
        analysis_jobs_table.put_item(Item=job_record)
        
        # Submit job to AWS Batch (async to avoid blocking the request)
        job_name = f"analysis-{new_analysis_id}-{sample_id}-run{new_run_number}"
        
        # Prepare environment variables
        env_vars = [
            {'name': 'SAMPLE_ID', 'value': sample_id},
            {'name': 'R1_FASTQ_PATH', 'value': f"s3://{RESULTS_BUCKET}/{r1_dest}"},
            {'name': 'ANALYSIS_ID', 'value': new_analysis_id},
            {'name': 'RESULTS_S3_PATH', 'value': f"s3://{RESULTS_BUCKET}/{results_path}"},
            {'name': 'INPUTS_S3_PATH', 'value': f"s3://{RESULTS_BUCKET}/{inputs_path}"},
            {'name': 'JOB_ID', 'value': job_id},
            {'name': 'PROJECT_ID', 'value': project_id},
            {'name': 'SUBMITTED_AT_JOB_ID', 'value': submitted_at_job_id},
            {'name': 'ANALYSIS_JOBS_TABLE', 'value': ANALYSIS_JOBS_TABLE},
            {'name': 'SAMPLES_TABLE', 'value': SAMPLES_TABLE},
            {'name': 'START_FROM_STEP', 'value': str(start_from_step)},  # New: start from step
            {'name': 'ANALYSIS_PARAMETERS', 'value': json.dumps(analysis_params)},  # New: custom parameters
            {'name': 'ORIGINAL_ANALYSIS_ID', 'value': analysis_id},  # Original analysis ID for backward compatibility
            {'name': 'ORIGINAL_RUN_NUMBER', 'value': str(run_number)},  # Run number of job we're re-running from (for S3 paths)
            {'name': 'STEP_ANALYSIS_MAP', 'value': json.dumps(step_analysis_map)}  # Map of step_num -> analysis_id for finding outputs
        ]
        
        if r2_dest:
            env_vars.append({'name': 'R2_FASTQ_PATH', 'value': f"s3://{RESULTS_BUCKET}/{r2_dest}"})

        audit_actor = get_current_user()

        def _submit_batch_job_background():
            try:
                # Copy FASTQ files to inputs folder (needed before Batch starts).
                local_s3_client = boto3.client('s3', region_name=AWS_REGION)
                local_s3_client.copy_object(
                    CopySource={'Bucket': UPLOADS_BUCKET, 'Key': sample['r1_fastq_path']},
                    Bucket=RESULTS_BUCKET,
                    Key=r1_dest,
                )
                if r2_dest:
                    local_s3_client.copy_object(
                        CopySource={'Bucket': UPLOADS_BUCKET, 'Key': sample['r2_fastq_path']},
                        Bucket=RESULTS_BUCKET,
                        Key=r2_dest,
                    )

                local_batch_client = boto3.client('batch', region_name=AWS_REGION)
                batch_response = local_batch_client.submit_job(
                    jobName=job_name,
                    jobQueue=selected_job_queue,
                    jobDefinition=selected_job_definition,
                    containerOverrides={
                        'environment': env_vars
                    }
                )
                
                analysis_jobs_table.update_item(
                    Key={
                        'project_id': project_id,
                        'submitted_at_job_id': submitted_at_job_id
                    },
                    UpdateExpression='SET batch_job_id = :bid, #status = :status',
                    ExpressionAttributeNames={'#status': 'status'},
                    ExpressionAttributeValues={':bid': batch_response['jobId'], ':status': 'queued'}
                )

                # Log audit only after the Batch job is actually submitted.
                log_audit(
                    'rerun_analysis',
                    {
                        'job_id': job_id,
                        'analysis_id': new_analysis_id,
                        'sample_id': sample_id,
                        'original_analysis_id': analysis_id,
                        'original_run_number': run_number,
                        'start_from_step': start_from_step
                    },
                    actor=audit_actor,
                )
            except Exception as bg_err:
                logger.error(
                    f'Background submit_job failed for rerun job_id={job_id}: {str(bg_err)}',
                    exc_info=True,
                )
                try:
                    analysis_jobs_table.update_item(
                        Key={
                            'project_id': project_id,
                            'submitted_at_job_id': submitted_at_job_id
                        },
                        UpdateExpression='SET #status = :status, error_message = :msg',
                        ExpressionAttributeNames={'#status': 'status'},
                        ExpressionAttributeValues={
                            ':status': 'failed',
                            ':msg': str(bg_err)[:1000],
                        },
                    )
                except Exception:
                    pass

        threading.Thread(target=_submit_batch_job_background, daemon=True).start()
        
        if analysis_params_use_profile(analysis_params):
            flash(
                f'Analysis re-run submitted (full profile pipeline). New run number: {new_run_number}',
                'success',
            )
        else:
            flash(
                f'Analysis re-run submitted! Starting from step {start_from_step}. New run number: {new_run_number}',
                'success',
            )
        return redirect(url_for('sample_detail', sample_id=sample_id))
        
    except Exception as e:
        logger.error(f"Error re-running analysis: {str(e)}", exc_info=True)
        flash(f'Error re-running analysis: {str(e)}', 'error')
        return redirect(url_for('view_results', analysis_id=analysis_id, sample_id=sample_id, run_number=run_number))


@app.route('/download/<bucket>/<path:key>')
@login_required
def download_file(bucket, key):
    """Download file from S3"""
    try:
        # Generate presigned URL
        url = s3_client.generate_presigned_url(
            'get_object',
            Params={'Bucket': bucket, 'Key': key},
            ExpiresIn=3600
        )
        return redirect(url)
    except Exception as e:
        flash(f'Error generating download link: {str(e)}', 'error')
        return redirect(url_for('index'))


@app.route('/api/jobs/<job_id>/status')
def api_job_status(job_id):
    """API endpoint to get job status"""
    try:
        # Use job-id-index to get job by job_id
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            return jsonify({'error': 'Job not found'}), 404
        job = jobs[0]
        
        # Update from Batch if needed
        if job.get('batch_job_id'):
            try:
                batch_job = batch_client.describe_jobs(jobs=[job['batch_job_id']])
                if batch_job.get('jobs'):
                    batch_details = batch_job['jobs'][0]
                    batch_status = batch_details['status']
                    job['batch_status_raw'] = batch_status
                    job['batch_status_reason'] = get_batch_failure_reason(batch_details)
                    new_status = merge_status_with_batch(
                        job.get('status'),
                        batch_status,
                        error_message=job.get('error_message'),
                        batch_job=batch_details
                    )
                    if new_status != job.get('status'):
                        # Use primary key for update
                        analysis_jobs_table.update_item(
                            Key={
                                'project_id': job['project_id'],
                                'submitted_at_job_id': job['submitted_at_job_id']
                            },
                            UpdateExpression='SET #status = :status REMOVE cancel_requested, cancel_requested_at',
                            ExpressionAttributeNames={'#status': 'status'},
                            ExpressionAttributeValues={':status': new_status}
                        )
                        job['status'] = new_status
            except Exception:
                pass
        
        return jsonify(job)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/job/<job_id>/cancel', methods=['POST'])
def cancel_job(job_id):
    """Cancel a queued or running job"""
    try:
        # Get job using job-id-index
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Job not found', 'error')
            return redirect(url_for('jobs_list'))
        
        job = jobs[0]
        status = job.get('status', '')

        # Determine if job is cancellable based on app status OR live Batch status.
        batch_status = None
        if job.get('batch_job_id'):
            try:
                batch_resp = batch_client.describe_jobs(jobs=[job['batch_job_id']])
                if batch_resp.get('jobs'):
                    batch_status = batch_resp['jobs'][0].get('status')
            except Exception as e:
                logger.warning(f"Error checking Batch job status before cancel: {str(e)}")

        cancellable_batch_statuses = {'SUBMITTED', 'PENDING', 'RUNNABLE', 'STARTING', 'RUNNING'}
        can_cancel = (status in ['queued', 'running']) or (batch_status in cancellable_batch_statuses)
        if not can_cancel:
            detail = f"{status}"
            if batch_status:
                detail += f" (Batch: {batch_status})"
            flash(f'Cannot cancel job with status: {detail}', 'error')
            return redirect(request.referrer or url_for('jobs_list'))

        active_batch_statuses = {'SUBMITTED', 'PENDING', 'RUNNABLE', 'STARTING', 'RUNNING'}
        batch_active = batch_status in active_batch_statuses

        # Cancel/terminate in Batch when batch_job_id exists.
        if job.get('batch_job_id') and batch_status:
            try:
                if batch_status in {'RUNNING', 'STARTING'}:
                    # Force-stop active container execution.
                    batch_client.terminate_job(
                        jobId=job['batch_job_id'],
                        reason='Terminated by user via Flask UI'
                    )
                elif batch_status in {'SUBMITTED', 'PENDING', 'RUNNABLE'}:
                    # Prevent pending/runnable attempts from starting.
                    batch_client.cancel_job(
                        jobId=job['batch_job_id'],
                        reason='Cancelled by user via Flask UI'
                    )
            except Exception as e:
                logger.warning(f"Error cancelling/terminating Batch job: {str(e)}")

        # Keep status non-terminal while Batch is still active to avoid
        # "cancelled + running" mismatches in UI during termination lag.
        if batch_active:
            analysis_jobs_table.update_item(
                Key={
                    'project_id': job['project_id'],
                    'submitted_at_job_id': job['submitted_at_job_id']
                },
                UpdateExpression='SET cancel_requested = :cr, cancel_requested_at = :ts',
                ExpressionAttributeValues={
                    ':cr': True,
                    ':ts': datetime.utcnow().isoformat()
                }
            )
        else:
            analysis_jobs_table.update_item(
                Key={
                    'project_id': job['project_id'],
                    'submitted_at_job_id': job['submitted_at_job_id']
                },
                UpdateExpression='SET #status = :status',
                ExpressionAttributeNames={'#status': 'status'},
                ExpressionAttributeValues={':status': 'cancelled'}
            )
        
        log_audit('cancel_job', {'job_id': job_id, 'project_id': job.get('project_id')}, 
                 'job', job_id)
        
        if batch_active:
            flash('Cancellation requested. Waiting for Batch to stop the job.', 'success')
        else:
            flash('Job cancelled successfully', 'success')
        return redirect(request.referrer or url_for('jobs_list'))
    
    except Exception as e:
        flash(f'Error cancelling job: {str(e)}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))


@app.route('/job/<job_id>/delete', methods=['POST'])
def delete_job(job_id):
    """Delete a job record from DynamoDB and optionally S3 results"""
    try:
        # Get job using job-id-index
        jobs_response = analysis_jobs_table.query(
            IndexName='job-id-index',
            KeyConditionExpression='job_id = :jid',
            ExpressionAttributeValues={':jid': job_id}
        )
        jobs = jobs_response.get('Items', [])
        if not jobs:
            flash('Job not found', 'error')
            return redirect(url_for('jobs_list'))
        
        job = jobs[0]
        status = job.get('status', '')

        # Prevent deletion when app status OR live Batch status is non-terminal.
        batch_status = None
        if job.get('batch_job_id'):
            try:
                batch_resp = batch_client.describe_jobs(jobs=[job['batch_job_id']])
                if batch_resp.get('jobs'):
                    batch_status = batch_resp['jobs'][0].get('status')
            except Exception as e:
                logger.warning(f"Error checking Batch job status before delete: {str(e)}")

        active_batch_statuses = {'SUBMITTED', 'PENDING', 'RUNNABLE', 'STARTING', 'RUNNING'}
        if status in ['queued', 'running'] or batch_status in active_batch_statuses:
            detail = f"{status}"
            if batch_status:
                detail += f" (Batch: {batch_status})"
            flash(f'Cannot delete active job ({detail}). Cancel it first.', 'error')
            return redirect(request.referrer or url_for('jobs_list'))
        
        # Check if user wants to delete S3 results too
        delete_s3 = request.form.get('delete_s3', 'false') == 'true'
        s3_results_path = job.get('s3_results_path', '')
        
        # Delete S3 results if requested
        if delete_s3 and s3_results_path:
            try:
                # Parse S3 path: s3://bucket/key
                if s3_results_path.startswith('s3://'):
                    parts = s3_results_path[5:].split('/', 1)
                    bucket = parts[0]
                    prefix = parts[1] if len(parts) > 1 else ''
                    
                    # List and delete all objects with this prefix
                    paginator = s3_client.get_paginator('list_objects_v2')
                    pages = paginator.paginate(Bucket=bucket, Prefix=prefix)
                    
                    deleted_count = 0
                    for page in pages:
                        if 'Contents' in page:
                            objects = [{'Key': obj['Key']} for obj in page['Contents']]
                            if objects:
                                s3_client.delete_objects(
                                    Bucket=bucket,
                                    Delete={'Objects': objects}
                                )
                                deleted_count += len(objects)
                    
                    # Also delete the inputs folder for this analysis
                    analysis_id = job.get('analysis_id', '')
                    if analysis_id:
                        inputs_prefix = f"{analysis_id}/inputs/"
                        try:
                            pages = paginator.paginate(Bucket=bucket, Prefix=inputs_prefix)
                            for page in pages:
                                if 'Contents' in page:
                                    objects = [{'Key': obj['Key']} for obj in page['Contents']]
                                    if objects:
                                        s3_client.delete_objects(
                                            Bucket=bucket,
                                            Delete={'Objects': objects}
                                        )
                        except Exception as e:
                            logger.warning(f"Error deleting inputs: {str(e)}")
                    
                    flash(f'Job and S3 results deleted successfully ({deleted_count} files removed)', 'success')
                else:
                    flash('Job deleted, but S3 path format was invalid', 'warning')
            except Exception as e:
                logger.error(f"Error deleting S3 results: {str(e)}")
                flash(f'Job record deleted, but error deleting S3 results: {str(e)}', 'warning')
        else:
            # Just delete DynamoDB record, keep S3 results
            flash(f'Job record deleted. S3 results preserved at: {s3_results_path}', 'success')
        
        # Delete from DynamoDB
        analysis_jobs_table.delete_item(
            Key={
                'project_id': job['project_id'],
                'submitted_at_job_id': job['submitted_at_job_id']
            }
        )
        
        log_audit('delete_job', {'job_id': job_id, 'project_id': job.get('project_id'), 
                                'delete_s3': delete_s3}, 'job', job_id)
        
        return redirect(request.referrer or url_for('jobs_list'))
    
    except Exception as e:
        flash(f'Error deleting job: {str(e)}', 'error')
        return redirect(request.referrer or url_for('jobs_list'))


@app.route('/admin/users', methods=['GET', 'POST'])
@admin_required
def manage_users():
    """Admin view to manage users - create and modify roles"""
    if request.method == 'GET':
        try:
            # List all users from Cognito
            response = cognito_client.list_users(UserPoolId=COGNITO_USER_POOL_ID)
            users = []
            
            for user in response.get('Users', []):
                username = user.get('Username', '')
                status = user.get('UserStatus', '')
                
                # Get attributes - list_users returns UserAttributes as a list
                user_attrs = user.get('UserAttributes', [])
                attributes = {attr['Name']: attr['Value'] for attr in user_attrs} if user_attrs else {}
                
                # If attributes are empty, try to fetch them directly
                if not attributes:
                    try:
                        user_detail = cognito_client.admin_get_user(
                            UserPoolId=COGNITO_USER_POOL_ID,
                            Username=username
                        )
                        user_attrs = user_detail.get('UserAttributes', [])
                        attributes = {attr['Name']: attr['Value'] for attr in user_attrs} if user_attrs else {}
                    except Exception as e:
                        logger.warning(f"Could not fetch attributes for user {username}: {str(e)}")
                        attributes = {}
                
                # Try to get email from attributes
                email = attributes.get('email', '')
                
                # If email is not in attributes, check if username is an email
                if not email and '@' in username:
                    email = username
                
                # If still no email, try to get from other possible attribute names
                if not email:
                    email = attributes.get('email_address', '') or attributes.get('preferred_username', '')
                
                # If still no email, use username as fallback (even if it's a UUID)
                if not email:
                    email = username
                
                role = attributes.get('custom:role', 'user')
                enabled = user.get('Enabled', True)
                
                users.append({
                    'username': username,
                    'email': email,
                    'role': role,
                    'status': status,
                    'enabled': enabled,
                    'created': user.get('UserCreateDate', '').isoformat() if user.get('UserCreateDate') else '',
                    'modified': user.get('UserLastModifiedDate', '').isoformat() if user.get('UserLastModifiedDate') else ''
                })
            
            # Sort by email
            users = sorted(users, key=lambda x: x.get('email', ''))
            
            return render_template('manage_users.html', users=users)
        except Exception as e:
            flash(f'Error loading users: {str(e)}', 'error')
            return render_template('manage_users.html', users=[])
    
    # POST - Create new user
    try:
        email = request.form.get('email', '').strip()
        role = request.form.get('role', 'user').strip()
        temporary_password = request.form.get('temporary_password', '').strip()
        
        if not email:
            flash('Email is required', 'error')
            return redirect(url_for('manage_users'))
        
        if not temporary_password:
            flash('Temporary password is required', 'error')
            return redirect(url_for('manage_users'))
        
        if role not in ['user', 'admin']:
            flash('Invalid role. Must be "user" or "admin"', 'error')
            return redirect(url_for('manage_users'))
        
        # Create user in Cognito
        user_attributes = [
            {'Name': 'email', 'Value': email},
            {'Name': 'email_verified', 'Value': 'true'},
            {'Name': 'custom:role', 'Value': role}
        ]
        
        cognito_client.admin_create_user(
            UserPoolId=COGNITO_USER_POOL_ID,
            Username=email,
            UserAttributes=user_attributes,
            TemporaryPassword=temporary_password,
            MessageAction='SUPPRESS'  # Don't send welcome email
        )
        
        # Set permanent password (force password change on first login)
        cognito_client.admin_set_user_password(
            UserPoolId=COGNITO_USER_POOL_ID,
            Username=email,
            Password=temporary_password,
            Permanent=False  # User must change password on first login
        )
        
        log_audit('create_user', {'email': email, 'role': role}, 'user', email)
        flash(f'User {email} created successfully with role "{role}". User must change password on first login.', 'success')
        return redirect(url_for('manage_users'))
    
    except ClientError as e:
        error_code = e.response['Error']['Code']
        if error_code == 'UsernameExistsException':
            flash(f'User with email {email} already exists', 'error')
        else:
            flash(f'Error creating user: {error_code}', 'error')
        return redirect(url_for('manage_users'))
    except Exception as e:
        logger.error(f"Error creating user: {str(e)}")
        flash(f'Error creating user: {str(e)}', 'error')
        return redirect(url_for('manage_users'))


@app.route('/admin/users/<username>/update-role', methods=['POST'])
@admin_required
def update_user_role(username):
    """Update user role"""
    try:
        new_role = request.form.get('role', '').strip()
        
        if new_role not in ['user', 'admin']:
            flash('Invalid role. Must be "user" or "admin"', 'error')
            return redirect(url_for('manage_users'))
        
        # Get current user to log old role
        try:
            user_response = cognito_client.admin_get_user(
                UserPoolId=COGNITO_USER_POOL_ID,
                Username=username
            )
            attributes = {attr['Name']: attr['Value'] for attr in user_response.get('UserAttributes', [])}
            old_role = attributes.get('custom:role', 'user')
        except:
            old_role = 'unknown'
        
        # Update user attribute
        cognito_client.admin_update_user_attributes(
            UserPoolId=COGNITO_USER_POOL_ID,
            Username=username,
            UserAttributes=[
                {'Name': 'custom:role', 'Value': new_role}
            ]
        )
        
        log_audit('update_user_role', {'username': username, 'old_role': old_role, 'new_role': new_role}, 
                 'user', username)
        
        flash(f'User role updated from "{old_role}" to "{new_role}"', 'success')
        return redirect(url_for('manage_users'))
    
    except Exception as e:
        logger.error(f"Error updating user role: {str(e)}")
        flash(f'Error updating user role: {str(e)}', 'error')
        return redirect(url_for('manage_users'))


@app.route('/admin/users/<username>/disable', methods=['POST'])
@admin_required
def disable_user(username):
    """Disable a user account"""
    try:
        cognito_client.admin_disable_user(
            UserPoolId=COGNITO_USER_POOL_ID,
            Username=username
        )
        
        log_audit('disable_user', {'username': username}, 'user', username)
        flash(f'User {username} disabled', 'success')
        return redirect(url_for('manage_users'))
    
    except Exception as e:
        logger.error(f"Error disabling user: {str(e)}")
        flash(f'Error disabling user: {str(e)}', 'error')
        return redirect(url_for('manage_users'))


@app.route('/admin/users/<username>/enable', methods=['POST'])
@admin_required
def enable_user(username):
    """Enable a user account"""
    try:
        cognito_client.admin_enable_user(
            UserPoolId=COGNITO_USER_POOL_ID,
            Username=username
        )
        
        log_audit('enable_user', {'username': username}, 'user', username)
        flash(f'User {username} enabled', 'success')
        return redirect(url_for('manage_users'))
    
    except Exception as e:
        logger.error(f"Error enabling user: {str(e)}")
        flash(f'Error enabling user: {str(e)}', 'error')
        return redirect(url_for('manage_users'))


@app.route('/admin/audit-logs')
@admin_required
def audit_logs():
    """Admin view of audit logs"""
    try:
        # Get filter parameters
        username_filter = request.args.get('username', '')
        action_filter = request.args.get('action', '')
        limit = int(request.args.get('limit', 100))
        
        # Query audit logs
        if username_filter:
            logs_response = audit_logs_table.query(
                IndexName='username-index',
                KeyConditionExpression='username = :un',
                ExpressionAttributeValues={':un': username_filter},
                ScanIndexForward=False,  # Newest first
                Limit=limit
            )
            logs = logs_response.get('Items', [])
        elif action_filter:
            logs_response = audit_logs_table.query(
                IndexName='action-index',
                KeyConditionExpression='#action = :act',
                ExpressionAttributeNames={'#action': 'action'},
                ExpressionAttributeValues={':act': action_filter},
                ScanIndexForward=False,  # Newest first
                Limit=limit
            )
            logs = logs_response.get('Items', [])
        else:
            # Scan all logs (limited)
            logs_response = audit_logs_table.scan(Limit=limit)
            logs = logs_response.get('Items', [])
            # Sort by timestamp descending
            logs = sorted(logs, key=lambda x: x.get('timestamp', ''), reverse=True)
        
        # Parse details JSON and enrich with email if missing
        for log in logs:
            if log.get('details'):
                try:
                    log['details_parsed'] = json.loads(log['details'])
                except:
                    log['details_parsed'] = log['details']
            
            # If email not stored, try to get it from Cognito
            if not log.get('email') and log.get('username') and log.get('username') != 'anonymous':
                try:
                    username = log.get('username')
                    user_detail = cognito_client.admin_get_user(
                        UserPoolId=COGNITO_USER_POOL_ID,
                        Username=username
                    )
                    user_attrs = user_detail.get('UserAttributes', [])
                    attributes = {attr['Name']: attr['Value'] for attr in user_attrs} if user_attrs else {}
                    email = attributes.get('email', '')
                    if not email and '@' in username:
                        email = username
                    log['email'] = email or username
                except Exception as e:
                    logger.warning(f"Could not fetch email for audit log username {username}: {str(e)}")
                    log['email'] = log.get('username', 'unknown')
            elif not log.get('email'):
                log['email'] = log.get('username', 'anonymous')
            
            # If Resource Type is "user", enrich Resource ID with email
            if log.get('resource_type') == 'user' and log.get('resource_id'):
                resource_id = log.get('resource_id')
                # Only fetch if it looks like a UUID (not already an email)
                if resource_id and '@' not in resource_id and len(resource_id) > 20:
                    try:
                        user_detail = cognito_client.admin_get_user(
                            UserPoolId=COGNITO_USER_POOL_ID,
                            Username=resource_id
                        )
                        user_attrs = user_detail.get('UserAttributes', [])
                        attributes = {attr['Name']: attr['Value'] for attr in user_attrs} if user_attrs else {}
                        email = attributes.get('email', '')
                        if email:
                            log['resource_id_email'] = email
                            log['resource_id_original'] = resource_id  # Keep original for reference
                    except Exception as e:
                        logger.warning(f"Could not fetch email for resource_id {resource_id}: {str(e)}")
                        # If fetch fails, keep original resource_id
        
        # Get unique usernames and actions for filter dropdowns
        # Also enrich usernames with emails for display
        all_logs = audit_logs_table.scan()
        all_items = all_logs.get('Items', [])
        unique_usernames = sorted(set(log.get('username', '') for log in all_items if log.get('username')))
        unique_actions = sorted(set(log.get('action', '') for log in all_items if log.get('action')))
        
        # Create a mapping of username -> email for filter dropdown
        username_email_map = {}
        for log in all_items:
            username = log.get('username', '')
            email = log.get('email', '')
            if username and email and '@' in email:
                username_email_map[username] = email
        
        return render_template('audit_logs.html', 
                             logs=logs,
                             username_filter=username_filter,
                             action_filter=action_filter,
                             unique_usernames=unique_usernames,
                             unique_actions=unique_actions,
                             username_email_map=username_email_map)
    except Exception as e:
        flash(f'Error loading audit logs: {str(e)}', 'error')
        return render_template('audit_logs.html', logs=[], unique_usernames=[], unique_actions=[])


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))  # Default to 5001 to avoid macOS AirPlay conflict
    debug = os.environ.get('FLASK_DEBUG', 'True').lower() == 'true'
    app.run(debug=debug, host='0.0.0.0', port=port)

