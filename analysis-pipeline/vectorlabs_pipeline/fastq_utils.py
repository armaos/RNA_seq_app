"""FASTQ file detection and selection utilities.

Matches the Perl Pipeline.pm getFastqsInDirectory() behavior:
when multiple FASTQ files exist in a directory, prefer BLASTX pre-filtered
files (.fltd.fastq) over originals.
"""

import re
from pathlib import Path


def find_fastq_pair(directory: Path) -> tuple[Path, Path]:
    """Find the best R1/R2 FASTQ pair in a directory.

    Resolution order (matching Perl Pipeline.pm getFastqsInDirectory):
    1. If 2+ files match '.fltd.fastq', use only those
    2. Otherwise use all FASTQ files

    From the selected set, picks R1 and R2 by the first '_R1_' / '_R2_'
    pattern match in the filename.

    Args:
        directory: Directory to search for FASTQ files

    Returns:
        (r1_path, r2_path) tuple

    Raises:
        FileNotFoundError: If a matching R1/R2 pair cannot be found
    """
    directory = Path(directory)

    # Gather all FASTQ files
    all_fastqs = []
    for pattern in ("*.fastq.gz", "*.fastq", "*.fq", "*.fq.gz"):
        all_fastqs.extend(directory.glob(pattern))

    if not all_fastqs:
        raise FileNotFoundError(f"No FASTQ files found in {directory}")

    # Prefer .fltd.fastq files (Perl: grep /\.fltd\.fastq/, @FastQs)
    filtered = [f for f in all_fastqs if ".fltd.fastq" in f.name]
    if len(filtered) >= 2:
        all_fastqs = filtered

    # Sort alphabetically (matching Perl: @FastQs = sort @FastQs)
    all_fastqs.sort(key=lambda p: p.name)

    # Find R1 and R2 by first _R1_ / _R2_ match in filename
    r1 = None
    r2 = None
    for fq in all_fastqs:
        matches = re.findall(r"_R[12]_", fq.name)
        if not matches:
            continue
        tag = matches[0]  # Use leftmost match
        if tag == "_R1_" and r1 is None:
            r1 = fq
        elif tag == "_R2_" and r2 is None:
            r2 = fq

    if r1 is None or r2 is None:
        raise FileNotFoundError(
            f"Could not find R1/R2 FASTQ pair in {directory}. "
            f"Files found: {[f.name for f in all_fastqs]}"
        )

    return r1, r2
