"""FASTQ resampling to a target read depth.

Replaces Perl cutFastq.pl. Resamples paired FASTQ files to a specified
read depth (by count or percentage of total reads).

Uses subprocess calls to zcat/gzip for decompression and pigz/gzip
for compression, matching the Perl approach.
"""

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Union

logger = logging.getLogger(__name__)

DEFAULT_DEPTH = 100000


def cut_fastq(
    directory: Union[str, Path],
    depth: str = str(DEFAULT_DEPTH),
) -> tuple[Path, Path]:
    """Resample FASTQ files to a target read depth.

    Args:
        directory: Directory containing paired FASTQ files
        depth: Target read depth - either a count (e.g., "100000")
               or a percentage (e.g., "25%")

    Returns:
        Tuple of (resampled_R1_path, resampled_R2_path)
    """
    work_dir = Path(directory)

    # Find paired FASTQs
    r1_file, r2_file = _find_fastq_pair(work_dir)
    logger.info(f"R1: {r1_file}, R2: {r2_file}")

    # Get existing read depth
    r1_depth = _count_reads(work_dir / r1_file)
    r2_depth = _count_reads(work_dir / r2_file)
    logger.info(f"Existing read depths: R1={r1_depth}, R2={r2_depth}")

    # Calculate target depth
    # Use R1 count as base for percentage calculations (matches Perl cutFastq.pl)
    target_depth = _parse_depth(depth, r1_depth)
    logger.info(f"Target depth: {target_depth}")

    # Check feasibility. If requested depth is above available reads, clamp to
    # the maximum feasible paired depth instead of failing the whole run.
    max_feasible_depth = min(r1_depth, r2_depth)
    if target_depth > max_feasible_depth:
        logger.warning(
            "Requested depth %s exceeds available reads (R1=%s, R2=%s). "
            "Using %s instead.",
            target_depth,
            r1_depth,
            r2_depth,
            max_feasible_depth,
        )
        target_depth = max_feasible_depth

    # Bypass if 100%
    if depth == "100%":
        logger.info("100% depth requested - no resampling needed")
        return work_dir / r1_file, work_dir / r2_file

    # Extract BatchID (matches Perl cutFastq.pl)
    batch_id = _get_batch_id(work_dir, r1_file)
    logger.info(f"Batch ID: '{batch_id}'")

    # Resample both files
    r1_output = _resample_fastq(work_dir / r1_file, target_depth, depth, batch_id)
    r2_output = _resample_fastq(work_dir / r2_file, target_depth, depth, batch_id)

    return r1_output, r2_output


def _find_fastq_pair(directory: Path) -> tuple[str, str]:
    """Find R1 and R2 FASTQ files in directory."""
    all_fq = []
    for pattern in ["*.fastq.gz", "*.fq.gz", "*.fastq", "*.fq"]:
        all_fq.extend(directory.glob(pattern))

    # Prefer .fltd. files if available (pre-filtered)
    filtered = [f for f in all_fq if ".fltd." in f.name]
    if len(filtered) >= 2:
        all_fq = filtered

    r1_file = None
    r2_file = None
    for f in sorted(all_fq):
        if "_R1_" in f.name and r1_file is None:
            r1_file = f.name
        elif "_R2_" in f.name and r2_file is None:
            r2_file = f.name

    if not r1_file or not r2_file:
        raise FileNotFoundError(
            f"Could not find R1 & R2 FASTQ files in {directory}"
        )

    return r1_file, r2_file


def _count_reads(fastq_path: Path) -> int:
    """Count reads in a FASTQ file (each read = 4 lines)."""
    if fastq_path.suffix == ".gz":
        cmd = f"zcat '{fastq_path}' | wc -l"
    else:
        cmd = f"wc -l < '{fastq_path}'"

    result = subprocess.run(
        cmd, shell=True, capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"Failed to count reads: {result.stderr}")

    line_count = int(result.stdout.strip().split()[0])
    return line_count // 4


def _parse_depth(depth: str, total_reads: int) -> int:
    """Parse depth string into an integer read count."""
    if "%" in depth:
        match = re.match(r"(\d+)%", depth)
        if not match:
            raise ValueError(f"Invalid percentage format: {depth}")
        percentage = int(match.group(1))
        return int(total_reads * percentage / 100)
    else:
        return int(depth)


def _get_batch_id(directory: Path, r1_filename: str) -> str:
    """Extract BatchID from .origin file or path pattern.

    Matches Perl cutFastq.pl / Pipeline.pm getBatchFromOriginFile:
    1. Try .origin file (BATCH=... line)
    2. Try path pattern: (BK|MY)...Exp## or (SC|YA)...
    3. Default to "-"
    """
    # 1. Try .origin file
    origin_file = directory / ".origin"
    if origin_file.exists():
        with open(origin_file) as f:
            for line in f:
                match = re.match(r"^BATCH=(.+?)$", line.strip())
                if match and match.group(1):
                    return match.group(1)

    # 2. Try path pattern matching (Perl lines 213-215)
    # Perl runs both regexes on the same string; both write to the same
    # named capture (?<Mat>...), so if both match the LAST one wins.
    # We replicate that: try both, keep the last match.
    location_string = str(directory.resolve()) + "/" + r1_filename
    batch_from_path = None
    match = re.search(r"((?:BK|MY).*?Exp\d{2,3})", location_string)
    if match:
        batch_from_path = match.group(1)
    match = re.search(r"((?:SC|YA)[_R\d]+)", location_string)
    if match:
        batch_from_path = match.group(1)
    if batch_from_path:
        return batch_from_path

    # 3. Default
    return "-"


def _resample_fastq(
    fastq_path: Path, target_depth: int, depth_label: str,
    batch_id: str = "-",
) -> Path:
    """Resample a single FASTQ file to target depth.

    Returns path to the resampled, compressed file.
    """
    # Build output filename (matches Perl: stem.BatchID.depth.fastq)
    stem = fastq_path.name
    for suffix in [".fastq.gz", ".fq.gz", ".fastq", ".fq"]:
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break

    output_name = f"{stem}.{batch_id}.{depth_label}.fastq"
    output_path = fastq_path.parent / output_name
    output_gz = fastq_path.parent / f"{output_name}.gz"

    # Remove existing output
    output_path.unlink(missing_ok=True)
    output_gz.unlink(missing_ok=True)

    # Resample: zcat | head -n (depth * 4)
    target_lines = target_depth * 4
    if fastq_path.suffix == ".gz":
        cmd = f"zcat '{fastq_path}' | head -n {target_lines} > '{output_path}'"
    else:
        cmd = f"head -n {target_lines} '{fastq_path}' > '{output_path}'"

    logger.info(f"Resampling: {cmd}")
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)

    if not output_path.exists():
        raise RuntimeError(f"Resampling failed: output not created")

    logger.info(f"Resampled file size: {output_path.stat().st_size / 1024:.2f} KiB")

    # Compress with pigz (fallback to gzip)
    pigz = shutil.which("pigz")
    if pigz:
        subprocess.run([pigz, str(output_path)], check=True)
    else:
        subprocess.run(["gzip", str(output_path)], check=True)

    logger.info(f"Compressed: {output_gz}")
    return output_gz
