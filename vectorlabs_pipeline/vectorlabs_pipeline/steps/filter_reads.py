"""Read pre-filtering using BLASTX against bait sequences.

Replaces Perl filterReads.pl. Converts R1 FASTQ to FASTA, runs BLASTX
against protein bait sequences, and filters both R1 and R2 to keep only
reads with hits.

Requires external tools: makeblastdb, blastx, seqtk
Optional: GNU parallel (for parallelized BLAST)
"""

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Union

from ..config import PipelineConfig
from ..patterns.bait_sequences import BAIT_SEQUENCES, DEFAULT_EVALUE

logger = logging.getLogger(__name__)


def filter_reads(
    directory: Union[str, Path],
    config: Optional[PipelineConfig] = None,
    bait_sequences: Optional[dict[str, str]] = None,
    evalue_override: Optional[str] = None,
) -> tuple[Path, Path]:
    """Pre-filter FASTQ reads using BLASTX against bait sequences.

    Args:
        directory: Directory containing paired FASTQ files
        config: Pipeline configuration
        bait_sequences: Optional override for bait sequences (from profile)
        evalue_override: Optional override for BLAST evalue (from profile)

    Returns:
        Tuple of (filtered_R1_path, filtered_R2_path)
    """
    work_dir = Path(directory)
    evalue = evalue_override or (config.blast.evalue if config else DEFAULT_EVALUE)
    baits = bait_sequences or BAIT_SEQUENCES

    # Find FASTQ pair
    r1_file, r2_file = _find_fastq_pair(work_dir)
    r1_path = work_dir / r1_file
    r2_path = work_dir / r2_file

    logger.info(f"Filtering reads in {work_dir}")
    logger.info(f"R1: {r1_file}, R2: {r2_file}")

    # Decompress if needed
    r1_decompressed = _decompress_if_needed(r1_path)
    r2_decompressed = _decompress_if_needed(r2_path)

    # Convert R1 to FASTA for BLAST
    r1_fasta = work_dir / r1_file.replace(".fastq.gz", ".fasta").replace(".fq.gz", ".fasta").replace(".fastq", ".fasta")
    _fastq_to_fasta(r1_decompressed, r1_fasta)

    read_count = _count_fasta_reads(r1_fasta)
    logger.info(f"Input read count: {read_count}")

    # Create bait FASTA and BLAST database
    bait_fasta = work_dir / "BaitDb.fasta"
    _write_bait_fasta(bait_fasta, baits)

    makeblastdb = shutil.which("makeblastdb")
    if not makeblastdb:
        raise FileNotFoundError("makeblastdb not found in PATH")

    subprocess.run(
        [makeblastdb, "-in", str(bait_fasta), "-dbtype", "prot",
         "-out", str(work_dir / "BaitDb")],
        check=True, capture_output=True,
    )

    # Run BLASTX
    hits_file = work_dir / "filterHits.bls"
    _run_blastx(r1_fasta, work_dir / "BaitDb", hits_file, evalue)

    # Extract unique read IDs
    wanted_ids = work_dir / "wanted_ids.lst"
    _extract_hit_ids(hits_file, wanted_ids)

    hit_count = _count_lines(wanted_ids)
    logger.info(f"Reads passing filter: {hit_count}")

    # Filter both R1 and R2 using seqtk
    r1_filtered = _derive_filtered_name(r1_decompressed)
    r2_filtered = _derive_filtered_name(r2_decompressed)

    _filter_with_seqtk(r1_decompressed, wanted_ids, r1_filtered)
    _filter_with_seqtk(r2_decompressed, wanted_ids, r2_filtered)

    # Compress ALL .fastq files in directory (matches Perl filterReads.pl)
    _compress_all_fastq(work_dir)

    r1_gz = Path(str(r1_filtered) + ".gz")
    r2_gz = Path(str(r2_filtered) + ".gz")

    # Cleanup intermediate files
    for f in [r1_fasta, bait_fasta, hits_file, wanted_ids]:
        f.unlink(missing_ok=True)
    for f in work_dir.glob("BaitDb.*"):
        f.unlink(missing_ok=True)

    return r1_gz, r2_gz


def _find_fastq_pair(directory: Path) -> tuple[str, str]:
    """Find R1 and R2 FASTQ files."""
    all_fq = []
    for pattern in ["*.fastq.gz", "*.fq.gz", "*.fastq", "*.fq"]:
        all_fq.extend(directory.glob(pattern))

    r1 = r2 = None
    for f in sorted(all_fq):
        if "_R1_" in f.name and r1 is None:
            r1 = f.name
        elif "_R2_" in f.name and r2 is None:
            r2 = f.name

    if not r1 or not r2:
        raise FileNotFoundError(f"Could not find R1 & R2 in {directory}")
    return r1, r2


def _decompress_if_needed(fastq_path: Path) -> Path:
    """Decompress .gz file if needed, return path to decompressed file.

    Matches Perl filterReads.pl: pigz -d -f (removes original .gz).
    """
    if not fastq_path.name.endswith(".gz"):
        return fastq_path

    decompressed = fastq_path.with_suffix("")
    if decompressed.exists():
        return decompressed

    logger.info(f"Decompressing: {fastq_path}")
    pigz = shutil.which("pigz")
    if pigz:
        subprocess.run([pigz, "-d", "-f", str(fastq_path)],
                       check=True, capture_output=True)
    else:
        subprocess.run(["gzip", "-d", "-f", str(fastq_path)],
                       check=True, capture_output=True)
    return decompressed


def _fastq_to_fasta(fastq_path: Path, fasta_path: Path) -> None:
    """Convert FASTQ to FASTA using sed."""
    cmd = f"sed '/^@/!d;s//>/;N' '{fastq_path}' > '{fasta_path}' 2>/dev/null"
    subprocess.run(cmd, shell=True, check=True)


def _count_fasta_reads(fasta_path: Path) -> int:
    """Count reads in a FASTA file."""
    result = subprocess.run(
        f"grep -c '>' '{fasta_path}'", shell=True,
        capture_output=True, text=True,
    )
    return int(result.stdout.strip()) if result.returncode == 0 else 0


# Bait header names matching Perl filterReads.pl
_BAIT_HEADER_NAMES = {
    "Heavy": "Heavy_Chain",
    "L_Kappa": "Kappa_Chain",
    "L_Lambda": "Lambda_Chain",
}


def _write_bait_fasta(output_path: Path, baits: Optional[dict[str, str]] = None) -> None:
    """Write bait sequences to a FASTA file."""
    sequences = baits or BAIT_SEQUENCES
    with open(output_path, "w") as f:
        for name, seq in sequences.items():
            header = _BAIT_HEADER_NAMES.get(name, name)
            f.write(f">{header}_Bait\n{seq}\n")


def _run_blastx(query_fasta: Path, db_path: Path, output: Path,
                evalue: str) -> None:
    """Run BLASTX, using GNU parallel if available."""
    parallel = shutil.which("parallel")
    blastx = shutil.which("blastx")
    if not blastx:
        raise FileNotFoundError("blastx not found in PATH")

    if parallel:
        cmd = (
            f"cat '{query_fasta}' | {parallel} --no-notice --block 500k "
            f"--recstart '>' --pipe '{blastx} -evalue {evalue} -outfmt 6 "
            f"-db {db_path} -query -' > '{output}'"
        )
    else:
        cmd = (
            f"{blastx} -query '{query_fasta}' -db '{db_path}' "
            f"-evalue {evalue} -outfmt 6 -out '{output}'"
        )

    logger.info(f"Running BLASTX: {cmd}")
    subprocess.run(cmd, shell=True, check=True)


def _extract_hit_ids(blast_output: Path, wanted_ids: Path) -> None:
    """Extract unique read IDs from BLAST output."""
    cmd = f"cut -f1 '{blast_output}' | sort -u > '{wanted_ids}'"
    subprocess.run(cmd, shell=True, check=True)


def _filter_with_seqtk(fastq_path: Path, ids_path: Path,
                       output_path: Path) -> None:
    """Filter FASTQ using seqtk subseq."""
    seqtk = shutil.which("seqtk")
    if not seqtk:
        raise FileNotFoundError("seqtk not found in PATH")

    cmd = f"{seqtk} subseq '{fastq_path}' '{ids_path}' > '{output_path}'"
    logger.info(f"Filtering: {cmd}")
    subprocess.run(cmd, shell=True, check=True)

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"Filtered output missing: {output_path}")


def _derive_filtered_name(fastq_path: Path) -> Path:
    """Derive .fltd.fastq name from input path."""
    name = fastq_path.name
    name = name.replace(".fastq", ".fltd.fastq")
    return fastq_path.parent / name


def _compress_all_fastq(directory: Path) -> None:
    """Compress all .fastq files in directory.

    Matches Perl filterReads.pl: finds all *.fastq files and runs
    pigz -p 12 on each (compresses originals and filtered alike).
    """
    pigz = shutil.which("pigz")
    for fq in sorted(directory.glob("*.fastq")):
        logger.info(f"Compressing: {fq}")
        if pigz:
            subprocess.run([pigz, "-p", "12", str(fq)], check=True)
        else:
            subprocess.run(["gzip", str(fq)], check=True)


def _count_lines(path: Path) -> int:
    """Count lines in a file."""
    result = subprocess.run(
        f"wc -l < '{path}'", shell=True, capture_output=True, text=True
    )
    return int(result.stdout.strip()) if result.returncode == 0 else 0
