"""Profile loading and management.

Profile file format (tab-delimited):
    Name  ReadDepth  Iterations  TimeAllowed  IsDefault  eValue  HSeq  LSeq  KSeq

Lines starting with '#' are comments. The default profile is marked with '*'
in the IsDefault column. Bait sequences and evalue are optional per-profile
overrides of the defaults in bait_sequences.py.

The bundled profiles.txt ships with the Python package. Users can override
by passing an explicit profile_file path or setting VECTORLABS_PROFILES env var.
"""

import logging
import os
from pathlib import Path
from typing import Optional, Union

from ..patterns.bait_sequences import BAIT_SEQUENCES, DEFAULT_EVALUE

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_NAME = "P1"

# Bundled profiles.txt location (shipped with the package)
_BUNDLED_PROFILES = Path(__file__).parent.parent / "profiles.txt"


def load_profiles(
    profile_file: Optional[Union[str, Path]] = None,
) -> dict[str, dict]:
    """Load run profiles from a profiles.txt file.

    Resolution order:
    1. Explicit profile_file parameter
    2. VECTORLABS_PROFILES environment variable
    3. profiles.txt in current working directory
    4. Bundled profiles.txt shipped with the package
    5. Hardcoded defaults (if all else fails)

    Returns:
        Dict mapping profile name -> profile dict with keys:
        read_depth, iterations, time_limit, is_default, evalue,
        heavy_seq, lambda_seq, kappa_seq
    """
    if profile_file is None:
        profile_file = _find_profile_file()

    profile_path = Path(profile_file)
    if not profile_path.exists():
        logger.warning(f"Profile file not found: {profile_path}")
        return _default_profiles()

    profiles: dict[str, dict] = {}

    with open(profile_path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("Name"):
                continue

            fields = line.split("\t")
            if len(fields) < 4:
                continue

            name = fields[0]
            read_depth = fields[1] if len(fields) > 1 else "100000"
            iterations = int(fields[2]) if len(fields) > 2 and fields[2].isdigit() else 1
            time_limit = fields[3] if len(fields) > 3 else "3600"

            # Validate time_limit is numeric
            try:
                float(time_limit)
            except ValueError:
                continue

            is_default = len(fields) > 4 and fields[4].strip() == "*"
            evalue = fields[5] if len(fields) > 5 and fields[5] else DEFAULT_EVALUE
            heavy_seq = fields[6] if len(fields) > 6 and fields[6] else None
            lambda_seq = fields[7] if len(fields) > 7 and fields[7] else None
            kappa_seq = fields[8] if len(fields) > 8 and fields[8] else None

            profiles[name] = {
                "read_depth": read_depth,
                "iterations": iterations,
                "time_limit": time_limit,
                "is_default": is_default,
                "evalue": evalue,
                "heavy_seq": heavy_seq,
                "lambda_seq": lambda_seq,
                "kappa_seq": kappa_seq,
            }

    logger.info(f"Loaded {len(profiles)} profiles from {profile_path}")
    return profiles


def get_default_profile(profiles: dict[str, dict]) -> str:
    """Get the name of the default profile (marked with '*').

    Falls back to DEFAULT_PROFILE_NAME if no default is marked.
    """
    for name, prof in profiles.items():
        if prof.get("is_default"):
            return name
    return DEFAULT_PROFILE_NAME


def get_profile_bait_sequences(
    profile: dict,
) -> tuple[str, dict[str, str]]:
    """Get evalue and bait sequences for a profile.

    Returns profile-specific overrides, falling back to defaults.

    Returns:
        (evalue, bait_sequences_dict)
    """
    evalue = profile.get("evalue", DEFAULT_EVALUE)

    baits = dict(BAIT_SEQUENCES)
    if profile.get("heavy_seq"):
        baits["Heavy"] = profile["heavy_seq"]
    if profile.get("lambda_seq"):
        baits["L_Lambda"] = profile["lambda_seq"]
    if profile.get("kappa_seq"):
        baits["L_Kappa"] = profile["kappa_seq"]

    return evalue, baits


def _find_profile_file() -> Path:
    """Find profiles.txt.

    Resolution order:
    1. VECTORLABS_PROFILES environment variable
    2. profiles.txt in current working directory
    3. Bundled profiles.txt shipped with the package
    """
    if "VECTORLABS_PROFILES" in os.environ:
        env_path = Path(os.environ["VECTORLABS_PROFILES"])
        if env_path.exists():
            return env_path

    cwd_path = Path.cwd() / "profiles.txt"
    if cwd_path.exists():
        return cwd_path

    if _BUNDLED_PROFILES.exists():
        return _BUNDLED_PROFILES

    return Path("profiles.txt")


def _default_profiles() -> dict[str, dict]:
    """Return hardcoded default profiles."""
    return {
        "Pt": {"read_depth": "10000", "iterations": 1, "time_limit": "1800",
               "is_default": False, "evalue": DEFAULT_EVALUE,
               "heavy_seq": None, "lambda_seq": None, "kappa_seq": None},
        "P1": {"read_depth": "100000", "iterations": 3, "time_limit": "10800",
               "is_default": True, "evalue": DEFAULT_EVALUE,
               "heavy_seq": None, "lambda_seq": None, "kappa_seq": None},
        "P2": {"read_depth": "500000", "iterations": 2, "time_limit": "36000",
               "is_default": False, "evalue": DEFAULT_EVALUE,
               "heavy_seq": None, "lambda_seq": None, "kappa_seq": None},
        "P3": {"read_depth": "25%", "iterations": 1, "time_limit": "86400",
               "is_default": False, "evalue": DEFAULT_EVALUE,
               "heavy_seq": None, "lambda_seq": None, "kappa_seq": None},
        "P4": {"read_depth": "100%", "iterations": 10, "time_limit": "86400",
               "is_default": False, "evalue": DEFAULT_EVALUE,
               "heavy_seq": None, "lambda_seq": None, "kappa_seq": None},
        "PC": {"read_depth": "100%", "iterations": 1, "time_limit": "172800",
               "is_default": False, "evalue": DEFAULT_EVALUE,
               "heavy_seq": None, "lambda_seq": None, "kappa_seq": None},
    }
