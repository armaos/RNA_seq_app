"""RSEM expression quantification wrapper.

Wraps RSEM for transcript-level expression quantification.
Matches Perl runRSEM.pl: runs rsem-prepare-reference then
rsem-calculate-expression with identical flags.
"""

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Union

from ..config import RSEMConfig, get_config

logger = logging.getLogger(__name__)

# Reference name used by Perl (hardcoded in runRSEM.pl)
RSEM_REFERENCE_NAME = "RSEM"


class RSEMRunner:
    """Wrapper for RSEM expression quantification.

    Runs RSEM to quantify transcript expression from aligned reads.
    Matches Perl runRSEM.pl by calling rsem-prepare-reference and
    rsem-calculate-expression directly with the same flags.

    Usage:
        >>> runner = RSEMRunner()
        >>> results = runner.run(trinity_fasta, left_fastq, right_fastq, output_prefix)
    """

    def __init__(self, config: Optional[RSEMConfig] = None):
        self.config = config or get_config().rsem
        self._prepare_path = self._find_tool("rsem-prepare-reference")
        self._calculate_path = self._find_tool("rsem-calculate-expression")

    def _find_tool(self, tool_name: str) -> str:
        """Find an RSEM tool executable."""
        tool_path = shutil.which(tool_name)
        if tool_path:
            return tool_path

        common_paths = [
            f"/usr/local/bin/{tool_name}",
            f"/usr/local/bin/RSEM/{tool_name}",
        ]

        for path in common_paths:
            if Path(path).exists():
                return path

        raise FileNotFoundError(
            f"{tool_name} not found. Please install RSEM or add it to PATH."
        )

    def prepare_reference(
        self,
        trinity_fasta: Union[str, Path],
        work_dir: Union[str, Path],
    ) -> None:
        """Prepare RSEM reference from Trinity output.

        Matches Perl: rsem-prepare-reference -p N -q --bowtie2 Trinity.fasta RSEM
        """
        ref_path = Path(work_dir) / RSEM_REFERENCE_NAME

        cmd = [
            self._prepare_path,
            "-p", str(self.config.threads),
            "-q",
            "--bowtie2",
            str(trinity_fasta),
            str(ref_path),
        ]

        logger.info(f"RSEM prepare: {' '.join(cmd)}")

        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            logger.error(f"rsem-prepare-reference failed: {result.stderr}")
            raise subprocess.CalledProcessError(
                result.returncode, cmd, result.stdout, result.stderr
            )

        logger.info("RSEM reference preparation complete")

    def calculate_expression(
        self,
        left_fastq: Union[str, Path],
        right_fastq: Union[str, Path],
        work_dir: Union[str, Path],
    ) -> Path:
        """Run RSEM expression calculation.

        Matches Perl: rsem-calculate-expression -p N -q --bowtie2
                      --no-bam-output --paired-end R1 R2 RSEM RSEM
        """
        ref_path = Path(work_dir) / RSEM_REFERENCE_NAME
        output_prefix = Path(work_dir) / RSEM_REFERENCE_NAME

        cmd = [
            self._calculate_path,
            "-p", str(self.config.threads),
            "-q",
            "--bowtie2",
            "--no-bam-output",
            "--paired-end",
            str(left_fastq),
            str(right_fastq),
            str(ref_path),
            str(output_prefix),
        ]

        logger.info(f"RSEM expression: {' '.join(cmd)}")

        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            logger.error(f"rsem-calculate-expression failed: {result.stderr}")
            raise subprocess.CalledProcessError(
                result.returncode, cmd, result.stdout, result.stderr
            )

        # Perl produces RSEM.genes.results
        results_file = Path(work_dir) / "RSEM.genes.results"
        if not results_file.exists():
            raise FileNotFoundError(
                f"RSEM results not found at {results_file}"
            )

        logger.info(f"RSEM expression complete: {results_file}")
        return results_file

    def cleanup(self, work_dir: Union[str, Path]) -> None:
        """Clean up RSEM intermediate files.

        Matches Perl: remove RSEM.stat/ directory, then unlink all RSEM* files.
        """
        work_dir = Path(work_dir)

        stat_dir = work_dir / "RSEM.stat"
        if stat_dir.exists():
            shutil.rmtree(stat_dir)

        for f in work_dir.glob("RSEM*"):
            if f.is_file():
                f.unlink()

        logger.info("RSEM cleanup complete")

    def run(
        self,
        trinity_fasta: Union[str, Path],
        left_fastq: Union[str, Path],
        right_fastq: Union[str, Path],
        sample_name: str,
        work_dir: Optional[Union[str, Path]] = None,
    ) -> Path:
        """Run full RSEM pipeline: prepare + calculate + copy + cleanup.

        Matches Perl runRSEM.pl workflow exactly:
        1. rsem-prepare-reference
        2. rsem-calculate-expression
        3. Copy RSEM.genes.results -> SampleName_rsem.genes.results.txt
        4. Cleanup intermediate files

        Args:
            trinity_fasta: Path to Trinity.fasta
            left_fastq: Path to left/R1 FASTQ file
            right_fastq: Path to right/R2 FASTQ file
            sample_name: Sample name for output file naming
            work_dir: Working directory (default: same dir as trinity_fasta)

        Returns:
            Path to final RSEM results file (SampleName_rsem.genes.results.txt)
        """
        if work_dir is None:
            work_dir = Path(trinity_fasta).parent
        work_dir = Path(work_dir)

        final_results = work_dir / f"{sample_name}_rsem.genes.results.txt"

        # Skip if already done (matches Perl behavior)
        if final_results.exists() and final_results.stat().st_size > 0:
            logger.info(f"RSEM output already exists: {final_results}, skipping")
            return final_results

        # Step 1: Prepare reference
        self.prepare_reference(trinity_fasta, work_dir)

        # Step 2: Calculate expression
        raw_results = self.calculate_expression(left_fastq, right_fastq, work_dir)

        # Step 3: Copy to final name (matches Perl)
        shutil.copy(raw_results, final_results)
        if not final_results.exists():
            raise RuntimeError(
                f"Failed to copy RSEM results: {raw_results} -> {final_results}"
            )

        # Step 4: Cleanup (matches Perl)
        self.cleanup(work_dir)

        logger.info(f"RSEM complete: {final_results}")
        return final_results


def run_rsem(
    trinity_fasta: Union[str, Path],
    left_fastq: Union[str, Path],
    right_fastq: Union[str, Path],
    sample_name: str,
    work_dir: Optional[Union[str, Path]] = None,
    config: Optional[RSEMConfig] = None,
) -> Path:
    """Convenience function to run RSEM."""
    runner = RSEMRunner(config)
    return runner.run(trinity_fasta, left_fastq, right_fastq, sample_name, work_dir)
