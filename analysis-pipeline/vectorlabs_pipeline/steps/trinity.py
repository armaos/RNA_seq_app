"""Trinity RNA-Seq assembler wrapper.

Wraps the Trinity de novo assembler for transcriptome assembly.
Matches Perl runTrinity.pl: same command arguments, failed commands
recovery, output file handling, and cleanup.
"""

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Union

from ..config import TrinityConfig, get_config

logger = logging.getLogger(__name__)

# Perl constants from runTrinity.pl
FAILED_CMDS_FILE = "FailedCommands"
MAX_FAILED_CMDS = 5


class TrinityRunner:
    """Wrapper for Trinity RNA-Seq assembler.

    Runs Trinity to assemble transcripts from paired-end FASTQ files.
    Includes Perl's failed commands recovery mechanism.

    Usage:
        >>> runner = TrinityRunner()
        >>> output = runner.run(left_fastq, right_fastq, work_dir)
    """

    def __init__(self, config: Optional[TrinityConfig] = None):
        self.config = config or get_config().trinity
        self._trinity_path = self._find_trinity()

    def _find_trinity(self) -> str:
        """Find Trinity executable."""
        trinity = shutil.which("Trinity")
        if trinity:
            return trinity

        common_paths = [
            "/usr/local/bin/Trinity",
            "/usr/local/bin/trinityrnaseq-2.2.0/Trinity",
            "Trinity",
        ]

        for path in common_paths:
            if Path(path).exists():
                return path

        raise FileNotFoundError(
            "Trinity not found. Please install Trinity or add it to PATH."
        )

    def build_command(
        self,
        left_fastq: Union[str, Path],
        right_fastq: Union[str, Path],
        output_dir: Optional[Union[str, Path]] = None,
    ) -> list[str]:
        """Build Trinity command line.

        Matches Perl: Trinity --seqType fq --max_memory 50G
        --bflyHeapSpaceMax 60G --bflyCPU 6 --left R1 --right R2 --CPU 6
        """
        cmd = [
            self._trinity_path,
            "--seqType", "fq",
            "--max_memory", self.config.max_memory,
            "--bflyHeapSpaceMax", self.config.heap_space,
            "--bflyCPU", str(self.config.threads),
            "--left", str(left_fastq),
            "--right", str(right_fastq),
            "--CPU", str(self.config.threads),
        ]

        if output_dir:
            cmd.extend(["--output", str(output_dir)])

        cmd.extend(self.config.extra_args)
        return cmd

    def _run_trinity(
        self,
        cmd: list[str],
        log_file: Optional[Union[str, Path]] = None,
    ) -> None:
        """Execute Trinity command, streaming output.

        Matches Perl: open(FH, "Trinity ... | tee -a trinity.progress.log |")
        """
        log_handle = None
        try:
            if log_file:
                log_handle = open(log_file, "a")

            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )

            for line in process.stdout:
                logger.debug(f"TRINITY: {line.rstrip()}")
                if log_handle:
                    log_handle.write(line)
                    log_handle.flush()

            process.wait()

            if process.returncode != 0:
                raise subprocess.CalledProcessError(
                    process.returncode, cmd
                )
        finally:
            if log_handle:
                log_handle.close()

    def run(
        self,
        left_fastq: Union[str, Path],
        right_fastq: Union[str, Path],
        output_dir: Optional[Union[str, Path]] = None,
        log_file: Optional[Union[str, Path]] = None,
        max_failed_commands: int = MAX_FAILED_CMDS,
    ) -> Path:
        """Run Trinity assembly with failed commands recovery.

        Matches Perl runTrinity.pl:
        1. Run Trinity
        2. If FailedCommands file exists with <= max failures,
           copy recursive_trinity.cmds.completed over recursive_trinity.cmds
           and re-run Trinity
        3. Find and return Trinity.fasta path

        Args:
            left_fastq: Path to left/R1 FASTQ file
            right_fastq: Path to right/R2 FASTQ file
            output_dir: Output directory
            log_file: Optional log file path
            max_failed_commands: Max allowed failed butterfly commands

        Returns:
            Path to Trinity.fasta output file
        """
        cmd = self.build_command(left_fastq, right_fastq, output_dir)
        log_path = log_file or "trinity.progress.log"

        logger.info(f"Running Trinity: {' '.join(cmd)}")

        # First run
        self._run_trinity(cmd, log_path)

        # Check for failed commands (Perl recovery mechanism)
        trinity_out = Path(output_dir) if output_dir else Path("trinity_out_dir")
        failed_cmds_path = trinity_out / FAILED_CMDS_FILE

        if failed_cmds_path.exists():
            # Count failed commands
            with open(failed_cmds_path) as f:
                n_failed = sum(1 for _ in f)

            if n_failed <= max_failed_commands:
                logger.info(
                    f"Failed Trinity commands detected [{n_failed}] "
                    f"below allowed limit of {max_failed_commands}, "
                    f"pretending everything worked and re-running..."
                )
                # Copy completed over cmds (Perl: cp recursive_trinity.cmds.completed recursive_trinity.cmds)
                completed = trinity_out / "recursive_trinity.cmds.completed"
                cmds_file = trinity_out / "recursive_trinity.cmds"
                if completed.exists():
                    shutil.copy(completed, cmds_file)

                # Re-run Trinity
                self._run_trinity(cmd, log_path)
            else:
                raise RuntimeError(
                    f"Failed Trinity commands [{n_failed}] exceed "
                    f"allowed limit of {max_failed_commands}"
                )

        # Find output file
        output_path = self._find_output(output_dir)
        logger.info(f"Trinity completed. Output: {output_path}")

        return output_path

    def _find_output(
        self, output_dir: Optional[Union[str, Path]] = None
    ) -> Path:
        """Find Trinity output file.

        Trinity output location varies by version:
        - <output_dir>/Trinity.fasta (older)
        - <output_dir>.Trinity.fasta (newer)
        - legacy nested patterns for backward compatibility
        """
        base_dir = Path(output_dir) if output_dir else Path("trinity_out_dir")
        parent_dir = base_dir.parent if output_dir else Path(".")
        base_name = base_dir.name

        candidates = [
            # Expected modern/older forms when output_dir is passed directly
            base_dir / "Trinity.fasta",
            parent_dir / f"{base_name}.Trinity.fasta",
            # Backward compatibility with older wrapper expectations
            parent_dir / "trinity_out_dir" / "Trinity.fasta",
            parent_dir / "trinity_out_dir.Trinity.fasta",
            # Default fallback when no output_dir provided
            Path("trinity_out_dir/Trinity.fasta"),
            Path("trinity_out_dir.Trinity.fasta"),
        ]

        for candidate in candidates:
            if candidate.exists():
                return candidate

        raise FileNotFoundError(
            f"Trinity output not found. Checked: {candidates}"
        )


def run_trinity(
    left_fastq: Union[str, Path],
    right_fastq: Union[str, Path],
    output_dir: Optional[Union[str, Path]] = None,
    config: Optional[TrinityConfig] = None,
) -> Path:
    """Convenience function to run Trinity."""
    runner = TrinityRunner(config)
    return runner.run(left_fastq, right_fastq, output_dir)
