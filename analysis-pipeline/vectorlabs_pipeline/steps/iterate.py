"""Iterative pipeline runner.

Replaces Perl shakeCan.pl. Runs the core pipeline N times in temporary
working directories, collecting results with iteration suffixes.

Each iteration:
1. Creates a clean temporary working directory
2. Symlinks FASTQ files from the input directory
3. Runs the full pipeline (Trinity -> RSEM -> BLAST -> idChains -> summarise)
4. Copies required output files to the results directory with _N suffix
"""

import logging
import shutil
import time
from pathlib import Path
from typing import Optional, Union

from ..config import PipelineConfig
from .id_chains import identify_chains
from .summarise import ChainSummariser
from ..io.output_writer import ChainResultWriter
from ..fastq_utils import find_fastq_pair

logger = logging.getLogger(__name__)

REQUIRED_OUTPUT_FILES = [
    "{sample}_Chains.Summary.txt",
    "{sample}.BLSTfltd.Trinity.fasta",
    "{sample}_Trinity.fasta",
    "{sample}_Results.txt",
    "{sample}_rsem.genes.results.txt",
]


def iterate_pipeline(
    directory: Union[str, Path],
    iterations: int = 3,
    output_dir: Optional[Union[str, Path]] = None,
    config: Optional[PipelineConfig] = None,
    perl_compat: bool = False,
    bait_sequences: Optional[dict[str, str]] = None,
    sample_name_override: Optional[str] = None,
) -> Path:
    """Run the pipeline iteratively.

    Args:
        directory: Input directory containing FASTQ files
        iterations: Number of iterations to run
        output_dir: Directory to store results (created if needed)
        config: Pipeline configuration
        perl_compat: Whether to use Perl-compatible mode
        sample_name_override: If set, force sample_name used for output filenames
            (useful when the directory name doesn't match the default regex).

    Returns:
        Path to the results directory
    """
    input_dir = Path(directory).resolve()
    if config is None:
        config = PipelineConfig()

    # Extract sample name (or override it)
    if sample_name_override:
        sample_name = sample_name_override
    else:
        import re
        match = re.search(r"((?:[cp]?Ab|Pr)\d+)", str(input_dir))
        sample_name = match.group(1) if match else "Sample"

    # Setup results directory
    if output_dir:
        results_dir = Path(output_dir)
    else:
        results_dir = input_dir / "Results"
    results_dir.mkdir(parents=True, exist_ok=True)

    # Create working directory base
    tag = str(int(time.time()))[-5:]
    wd_base = input_dir.parent / f"WD_{sample_name}_{tag}"

    home_dir = Path.cwd()

    for iteration in range(1, iterations + 1):
        logger.info(f"Iteration {iteration} of {iterations}")

        # Clean working directory
        if wd_base.exists():
            shutil.rmtree(wd_base)
        wd_base.mkdir(parents=True)

        # Symlink FASTQ files
        for fq in input_dir.glob("*.gz"):
            target = wd_base / fq.name
            if not target.exists():
                target.symlink_to(fq)

        # Run pipeline in working directory
        start_time = time.time()
        _run_single_pipeline(wd_base, sample_name, config, perl_compat, bait_sequences)
        elapsed = time.time() - start_time
        logger.info(f"Iteration {iteration} completed in {elapsed:.0f}s")

        # Collect output files
        collected = 0
        missing = []
        for template in REQUIRED_OUTPUT_FILES:
            filename = template.format(sample=sample_name)
            src = wd_base / filename
            dst = results_dir / f"{filename}_{iteration}"

            if src.exists():
                shutil.copy2(src, dst)
                collected += 1
            else:
                missing.append(filename)

        if missing:
            raise RuntimeError(
                f"Iteration {iteration} failed: required output files "
                f"missing: {', '.join(missing)}"
            )

        logger.info(
            f"Collected {collected}/{len(REQUIRED_OUTPUT_FILES)} "
            f"result files for iteration {iteration}"
        )

    # Cleanup working directory
    if wd_base.exists():
        shutil.rmtree(wd_base, ignore_errors=True)

    logger.info(
        f"{iterations} iterations of {sample_name} complete. "
        f"Results in {results_dir}"
    )
    return results_dir


def _run_single_pipeline(
    work_dir: Path,
    sample_name: str,
    config: PipelineConfig,
    perl_compat: bool,
    bait_sequences: Optional[dict[str, str]] = None,
) -> None:
    """Run a single pipeline iteration in the given directory."""
    from .trinity import TrinityRunner
    from .rsem import RSEMRunner
    from .blast_filter import BLASTFilter

    # Find FASTQ pair (prefer .fltd.fastq files, matching Perl behavior)
    left_fastq, right_fastq = find_fastq_pair(work_dir)

    # Step 1: Trinity
    trinity_fasta = work_dir / f"{sample_name}_Trinity.fasta"
    if not trinity_fasta.exists():
        logger.info("Running Trinity...")
        runner = TrinityRunner(config.trinity)
        # Keep Trinity outputs inside the iteration work directory so each run is
        # independent and cannot accidentally reuse a previous default
        # ./trinity_out_dir from another iteration.
        trinity_output = runner.run(
            left_fastq,
            right_fastq,
            output_dir=work_dir / "trinity_out_dir",
            log_file=work_dir / "trinity.progress.log",
        )
        shutil.copy(trinity_output, trinity_fasta)

    # Step 2: RSEM
    rsem_file = work_dir / f"{sample_name}_rsem.genes.results.txt"
    if not rsem_file.exists():
        logger.info("Running RSEM...")
        rsem_runner = RSEMRunner(config.rsem)
        rsem_file = rsem_runner.run(
            trinity_fasta, left_fastq, right_fastq,
            sample_name, work_dir=work_dir,
        )

    # Step 3: BLAST filter
    filtered_fasta = work_dir / f"{sample_name}.BLSTfltd.Trinity.fasta"
    if not filtered_fasta.exists():
        logger.info("Running BLAST filter...")
        blast = BLASTFilter(config=config.blast)
        filtered_fasta = blast.run(trinity_fasta, sample_name, perl_compat=perl_compat,
                                   bait_sequences=bait_sequences)

    # Step 4: Chain identification
    logger.info("Identifying chains...")
    chains = identify_chains(
        str(filtered_fasta),
        str(rsem_file),
        work_dir=str(work_dir),
        perl_compat=perl_compat,
    )

    # Write intermediate results (19-column idChains format)
    results_file = work_dir / f"{sample_name}_Results.txt"
    with ChainResultWriter(str(results_file), sample_name) as writer:
        writer.write_idchains_header()
        writer.write_chains_idchains(chains)

    # Step 5: Summarization
    logger.info("Summarizing chains...")
    summariser = ChainSummariser()
    rows = summariser.summarise(chains, sample_name)

    summary_file = work_dir / f"{sample_name}_Chains.Summary.txt"
    summariser.write(rows, str(summary_file), work_dir=str(work_dir))
