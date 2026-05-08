"""Read pre-filtering using BLASTX against bait sequences.

Replaces Perl filterReads.pl. Converts R1 FASTQ to FASTA, runs BLASTX
against protein bait sequences, and filters both R1 and R2 to keep only
reads with hits.

Requires external tools: makeblastdb, blastx, seqtk
Optional: GNU parallel (for parallelized BLAST)
"""

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Union

from ..config import PipelineConfig
from ..patterns.bait_sequences import BAIT_SEQUENCES, BLAST_THREADS, DEFAULT_EVALUE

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
        config: Pipeline configuration (``blast.threads`` → ``blastx -num_threads``;
            defaults to ``BLAST_THREADS`` if ``config`` is omitted)
        bait_sequences: Optional override for bait sequences (from profile)
        evalue_override: Optional override for BLAST evalue (from profile)

    Returns:
        Tuple of (filtered_R1_path, filtered_R2_path)
    """
    work_dir = Path(directory)
    evalue = evalue_override or (config.blast.evalue if config else DEFAULT_EVALUE)
    blast_threads = max(
        1,
        int(config.blast.threads) if config else BLAST_THREADS,
    )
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

    # Log key file sizes and /tmp free space right before BLAST.
    _log_pre_blast_file_sizes(r1_path, r2_path, r1_decompressed, r2_decompressed, r1_fasta)

    # Log process/runtime limits right before BLAST for diagnostics.
    log_system_debug()

    # Run BLASTX in chunks to reduce peak thread/resource pressure.
    hits_file = work_dir / "filterHits.bls"
    _run_blastx_chunked(r1_fasta, work_dir / "BaitDb", hits_file, evalue, blast_threads)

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
    shutil.rmtree(work_dir / "blast_chunks", ignore_errors=True)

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


def _fmt_size(num_bytes: int) -> str:
    """Human-readable size for logs."""
    value = float(max(0, int(num_bytes)))
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    return f"{value:.2f} {units[idx]}"


def _log_pre_blast_file_sizes(
    r1_gz: Path,
    r2_gz: Path,
    r1_decompressed: Path,
    r2_decompressed: Path,
    r1_fasta: Path,
) -> None:
    """Log key file sizes and /tmp free space before BLAST."""
    for label, path in [
        ("R1 gz FASTQ", r1_gz),
        ("R2 gz FASTQ", r2_gz),
        ("R1 decompressed FASTQ", r1_decompressed),
        ("R2 decompressed FASTQ", r2_decompressed),
        ("R1 FASTA", r1_fasta),
    ]:
        try:
            size = path.stat().st_size
            logger.info(f"{label} size: {_fmt_size(size)} ({size} bytes) :: {path}")
        except Exception as e:
            logger.info(f"{label} size unavailable for {path}: {e}")

    try:
        total, used, free = shutil.disk_usage("/tmp")
        logger.info(
            f"/tmp disk usage: total={_fmt_size(total)}, used={_fmt_size(used)}, "
            f"free={_fmt_size(free)} ({free} bytes free)"
        )
    except Exception as e:
        logger.info(f"/tmp disk usage unavailable: {e}")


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


def log_system_debug() -> None:
    """Log runtime limits before BLAST to diagnose thread creation issues."""
    logger.info(f"os.cpu_count()={os.cpu_count()}")
    logger.info(f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS')}")
    logger.info(f"which time: {shutil.which('time')}")
    logger.info(f"/usr/bin/time exists? {Path('/usr/bin/time').exists()}")

    checks = [
        "echo '=== ulimit -a ===' && ulimit -a",
        "echo '=== ulimit -u ===' && ulimit -u",
        "echo '=== /proc/self/limits ===' && cat /proc/self/limits",
        "echo '=== nproc ===' && nproc",
        "echo '=== free -h ===' && free -h",
        "echo '=== df -h /tmp ===' && df -h /tmp",
        "echo '=== cgroup pids ===' && "
        "(cat /sys/fs/cgroup/pids.max 2>/dev/null || true) && "
        "(cat /sys/fs/cgroup/pids.current 2>/dev/null || true) && "
        "(cat /sys/fs/cgroup/pids/pids.max 2>/dev/null || true) && "
        "(cat /sys/fs/cgroup/pids/pids.current 2>/dev/null || true)",
    ]

    for cmd in checks:
        try:
            result = subprocess.run(
                cmd,
                shell=True,
                check=False,
                capture_output=True,
                text=True,
            )
            if result.stdout:
                logger.info(result.stdout.strip())
            if result.stderr:
                logger.info(result.stderr.strip())
        except Exception as e:
            logger.error(f"Debug check failed for command: {cmd} ; error={e}")


def _run_blastx(
    query_fasta: Path,
    db_path: Path,
    output: Path,
    evalue: str,
    num_threads: int,
) -> None:
    """Run BLASTX, using GNU parallel if available.

    num_threads is passed as blastx -num_threads (same source as launch
    job ``blast_threads`` / ``PipelineConfig.blast.threads``).
    """
    blastx = shutil.which("blastx")
    if not blastx:
        raise FileNotFoundError("blastx not found in PATH")

    nt = max(1, int(num_threads))
    cmd = [
        blastx,
        "-query", str(query_fasta),
        "-db", str(db_path),
        "-num_threads", str(nt),
        "-evalue", str(evalue),
        "-outfmt", "6",
        "-out", str(output),
    ]

    timed_cmd = cmd
    time_bin = "/usr/bin/time"
    if Path(time_bin).exists():
        timed_cmd = [time_bin, "-v", *cmd]
        logger.info(f"Running BLASTX with GNU time -v: {' '.join(timed_cmd)}")
    else:
        logger.info(f"Running BLASTX: {' '.join(cmd)}")

    result = subprocess.run(
        timed_cmd,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.stdout:
        logger.info(result.stdout.strip())
    if result.stderr:
        # For '/usr/bin/time -v', detailed metrics are emitted on stderr.
        logger.info(result.stderr.strip())
    if result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode,
            timed_cmd,
            output=result.stdout,
            stderr=result.stderr,
        )


def _split_fasta(
    query_fasta: Path,
    out_dir: Path,
    reads_per_chunk: int = 1000000,
) -> list[Path]:
    """Split FASTA into chunks with up to reads_per_chunk records each."""
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[Path] = []
    chunk_idx = 0
    read_idx = 0
    out_handle = None

    try:
        with open(query_fasta, "r") as inp:
            for line in inp:
                if line.startswith(">"):
                    if read_idx % reads_per_chunk == 0:
                        if out_handle:
                            out_handle.close()
                        out_path = out_dir / f"chunk_{chunk_idx:04d}.fasta"
                        out_handle = open(out_path, "w")
                        chunks.append(out_path)
                        chunk_idx += 1
                    read_idx += 1
                if out_handle:
                    out_handle.write(line)
    finally:
        if out_handle:
            out_handle.close()

    return chunks


def _run_blastx_chunked(
    query_fasta: Path,
    db_path: Path,
    output: Path,
    evalue: str,
    num_threads: int,
    reads_per_chunk: int = 1000000,
) -> None:
    """Run BLASTX per FASTA chunk and merge outputs."""
    chunk_dir = query_fasta.parent / "blast_chunks"
    chunks = _split_fasta(query_fasta, chunk_dir, reads_per_chunk=reads_per_chunk)
    if not chunks:
        raise RuntimeError(f"No FASTA chunks created from {query_fasta}")
    logger.info(
        f"Running chunked BLASTX: {len(chunks)} chunk(s), "
        f"reads_per_chunk={reads_per_chunk}, num_threads={num_threads}"
    )

    with open(output, "w") as out_fh:
        for idx, chunk in enumerate(chunks, start=1):
            chunk_out = chunk.with_suffix(".bls")
            size = chunk.stat().st_size
            logger.info(
                f"BLASTX chunk {idx}/{len(chunks)}: {chunk} "
                f"size={_fmt_size(size)} ({size} bytes)"
            )
            _run_blastx(chunk, db_path, chunk_out, evalue, num_threads)
            if chunk_out.exists():
                with open(chunk_out, "r") as fh:
                    shutil.copyfileobj(fh, out_fh)
                chunk_out.unlink(missing_ok=True)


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

    Matches Perl filterReads.pl behavior with a safer pigz thread cap.
    """
    pigz = shutil.which("pigz")
    pigz_threads = str(min(4, os.cpu_count() or 1))
    for fq in sorted(directory.glob("*.fastq")):
        logger.info(f"Compressing: {fq}")
        if pigz:
            subprocess.run([pigz, "-p", pigz_threads, str(fq)], check=True)
        else:
            subprocess.run(["gzip", str(fq)], check=True)


def _count_lines(path: Path) -> int:
    """Count lines in a file."""
    result = subprocess.run(
        f"wc -l < '{path}'", shell=True, capture_output=True, text=True
    )
    return int(result.stdout.strip()) if result.returncode == 0 else 0
