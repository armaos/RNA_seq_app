"""BLAST-based Trinity contig filtering.

Filters Trinity contigs using BLAST against antibody bait sequences
to identify immunoglobulin-like sequences.

This matches the Perl bTrinityResults.pl workflow:
1. Create nucleotide BLAST database from Trinity.fasta
2. Run tblastn with Heavy, Kappa, Lambda bait sequences
3. Parse results to get matching contig IDs
4. Filter Trinity.fasta to keep only matching contigs
"""

import logging
import subprocess
import shutil
import tempfile
from pathlib import Path
from typing import Optional, Union

from Bio import SeqIO

from ..config import BLASTConfig, get_config
from ..patterns.bait_sequences import BAIT_SEQUENCES, DEFAULT_EVALUE, BLAST_THREADS

logger = logging.getLogger(__name__)


class BLASTFilter:
    """Filters Trinity contigs using BLAST with bait sequences.

    This implements the Perl bTrinityResults.pl approach:
    1. Create BLAST DB FROM Trinity.fasta (nucleotide)
    2. Query with protein bait sequences using tblastn
    3. Filter contigs that match any bait sequence

    Usage:
        >>> filter = BLASTFilter()
        >>> filtered = filter.run(trinity_fasta, sample_name)
    """

    def __init__(
        self,
        database_dir: Optional[Union[str, Path]] = None,  # Not used, kept for API compat
        config: Optional[BLASTConfig] = None,
    ):
        """Initialize BLAST filter.

        Args:
            database_dir: Ignored (kept for API compatibility)
            config: BLAST configuration
        """
        self.config = config or get_config().blast
        self._makeblastdb_path = self._find_tool("makeblastdb")
        self._tblastn_path = self._find_tool("tblastn")

    def _find_tool(self, tool_name: str) -> str:
        """Find BLAST+ tool executable.

        Args:
            tool_name: Name of tool (makeblastdb, tblastn, etc.)

        Returns:
            Path to executable

        Raises:
            FileNotFoundError: If tool not found
        """
        tool_path = shutil.which(tool_name)
        if tool_path:
            return tool_path

        common_paths = [
            f"/usr/local/bin/{tool_name}",
            f"/usr/bin/{tool_name}",
        ]

        for path in common_paths:
            if Path(path).exists():
                return path

        raise FileNotFoundError(
            f"{tool_name} not found. Please install BLAST+ or add it to PATH."
        )

    def create_blast_db(
        self,
        trinity_fasta: Union[str, Path],
        db_name: str = "T_AssembledDB",
    ) -> Path:
        """Create nucleotide BLAST database from Trinity.fasta.

        Args:
            trinity_fasta: Path to Trinity.fasta
            db_name: Name for the database

        Returns:
            Path to database (without extension)
        """
        trinity_path = Path(trinity_fasta)
        work_dir = trinity_path.parent
        db_path = work_dir / db_name

        cmd = [
            self._makeblastdb_path,
            "-in",
            str(trinity_path),
            "-dbtype",
            "nucl",
            "-out",
            str(db_path),
        ]

        logger.info(f"Creating BLAST database: {' '.join(cmd)}")

        result = subprocess.run(cmd, capture_output=True, text=True)

        if result.returncode != 0:
            logger.error(f"makeblastdb failed: {result.stderr}")
            raise subprocess.CalledProcessError(
                result.returncode, cmd, result.stdout, result.stderr
            )

        logger.info(f"Created BLAST database: {db_path}")
        return db_path

    def run_tblastn(
        self,
        bait_name: str,
        bait_sequence: str,
        db_path: Union[str, Path],
        output_file: Union[str, Path],
    ) -> Path:
        """Run tblastn with a bait sequence against the Trinity database.

        Args:
            bait_name: Name of bait (e.g., "Heavy")
            bait_sequence: Protein sequence to use as query
            db_path: Path to BLAST database
            output_file: Output file for BLAST results

        Returns:
            Path to BLAST results file
        """
        # Create temporary FASTA file for query
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".fasta", delete=False
        ) as tmp:
            tmp.write(f">{bait_name}\n{bait_sequence}\n")
            query_file = tmp.name

        try:
            evalue = self.config.evalue if self.config.evalue else DEFAULT_EVALUE
            threads = self.config.threads if self.config.threads else BLAST_THREADS

            cmd = [
                self._tblastn_path,
                "-query",
                query_file,
                "-db",
                str(db_path),
                "-out",
                str(output_file),
                "-outfmt",
                "6 qseqid sseqid sseq sstart send evalue bitscore",
                "-num_threads",
                str(threads),
                "-evalue",
                str(evalue),
            ]

            logger.info(f"Running tblastn for {bait_name}: {' '.join(cmd)}")

            result = subprocess.run(cmd, capture_output=True, text=True)

            if result.returncode != 0:
                logger.error(f"tblastn failed: {result.stderr}")
                raise subprocess.CalledProcessError(
                    result.returncode, cmd, result.stdout, result.stderr
                )

            return Path(output_file)
        finally:
            # Clean up temporary query file
            Path(query_file).unlink(missing_ok=True)

    def parse_blast_hits(self, blast_file: Union[str, Path]) -> set[str]:
        """Parse BLAST results to get matching contig IDs.

        Args:
            blast_file: Path to BLAST tabular output

        Returns:
            Set of contig IDs that had BLAST hits
        """
        hits = set()
        blast_path = Path(blast_file)

        if not blast_path.exists() or blast_path.stat().st_size == 0:
            return hits

        with open(blast_path, "r") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                fields = line.strip().split("\t")
                if len(fields) >= 2:
                    # Column 1 (index 1) is sseqid (subject/contig ID)
                    # Only keep Trinity contigs (matches Perl: unless (/TRINITY_/) {next;})
                    if "TRINITY_" not in fields[1]:
                        continue
                    hits.add(fields[1])

        return hits

    def filter_fasta(
        self,
        input_fasta: Union[str, Path],
        output_fasta: Union[str, Path],
        contig_ids: set[str],
    ) -> int:
        """Filter FASTA to keep only specified contigs.

        Args:
            input_fasta: Input FASTA file
            output_fasta: Output FASTA file
            contig_ids: Set of contig IDs to keep

        Returns:
            Number of sequences written
        """
        count = 0
        with open(output_fasta, "w") as out_handle:
            for record in SeqIO.parse(str(input_fasta), "fasta"):
                if record.id in contig_ids:
                    SeqIO.write(record, out_handle, "fasta")
                    count += 1

        logger.info(f"Filtered {count} sequences to {output_fasta}")
        return count

    def run(
        self,
        trinity_fasta: Union[str, Path],
        sample_name: str,
        species: str = "mouse",  # Kept for API compat, not used
        hc_isotype: str = "IgG1",  # Kept for API compat, not used
        lc_isotype: str = "kappa",  # Kept for API compat, not used
        perl_compat: bool = False,
        bait_sequences: Optional[dict[str, str]] = None,
    ) -> Path:
        """Run complete BLAST filtering pipeline.

        Matches Perl bTrinityResults.pl workflow:
        1. Create BLAST DB from Trinity.fasta
        2. Run tblastn with Heavy, Kappa, Lambda bait sequences
        3. Collect unique contig IDs from all hits
        4. Filter Trinity.fasta to keep only matching contigs

        Args:
            trinity_fasta: Path to Trinity.fasta
            sample_name: Sample name for output files
            species: Ignored (API compatibility)
            hc_isotype: Ignored (API compatibility)
            lc_isotype: Ignored (API compatibility)
            perl_compat: If True, output contigs in Perl order
                (Heavy first, then Lambda, then Kappa with dedup)
            bait_sequences: Optional override for bait sequences (from profile)

        Returns:
            Path to filtered FASTA file
        """
        trinity_path = Path(trinity_fasta)
        work_dir = trinity_path.parent
        baits = bait_sequences or BAIT_SEQUENCES

        # Step 1: Create BLAST database from Trinity.fasta
        logger.info("Creating BLAST database from Trinity.fasta")
        db_path = self.create_blast_db(trinity_fasta)

        # Step 2: Run tblastn for each bait sequence
        all_hits: set[str] = set()
        # For perl_compat: per-bait matching FASTA files in order
        per_bait_fastas: list[Path] = []

        for bait_name, bait_seq in baits.items():
            output_file = work_dir / f"{bait_name}.bls"
            matching_fasta = work_dir / f"{bait_name}.matching.fasta"

            try:
                self.run_tblastn(bait_name, bait_seq, db_path, output_file)
                hits = self.parse_blast_hits(output_file)
                logger.info(f"{bait_name}: {len(hits)} unique contig hits")

                # Write matching contigs to separate file (like Perl does)
                if hits:
                    self.filter_fasta(trinity_fasta, matching_fasta, hits)
                    if perl_compat:
                        per_bait_fastas.append(matching_fasta)

                all_hits.update(hits)

            except Exception as e:
                logger.warning(f"BLAST for {bait_name} failed: {e}")
                continue

        logger.info(f"Total unique hits across all baits: {len(all_hits)}")

        # Step 3: Create combined filtered FASTA
        output_fasta = work_dir / f"{sample_name}.BLSTfltd.Trinity.fasta"

        if not all_hits:
            logger.warning(
                "No BLAST hits found! This may indicate a problem. "
                "Creating empty output file."
            )
            output_fasta.touch()
        elif perl_compat and per_bait_fastas:
            # Perl order: concatenate HC, LC, KC matching FASTAs with dedup
            self._combine_fastas_with_dedup(per_bait_fastas, output_fasta)
        else:
            # Default: single pass through Trinity.fasta (Trinity file order)
            self.filter_fasta(trinity_fasta, output_fasta, all_hits)

        return output_fasta

    def _combine_fastas_with_dedup(
        self,
        fasta_files: list[Path],
        output_fasta: Union[str, Path],
    ) -> int:
        """Combine multiple FASTA files with deduplication.

        Matches Perl bTrinityResults.pl: processes HC, LC, KC matching
        FASTAs sequentially, writing each contig only on first encounter.

        Returns:
            Number of sequences written
        """
        seen = set()
        count = 0
        with open(output_fasta, "w") as out_handle:
            for fasta_file in fasta_files:
                if not fasta_file.exists():
                    continue
                for record in SeqIO.parse(str(fasta_file), "fasta"):
                    if record.id not in seen:
                        seen.add(record.id)
                        SeqIO.write(record, out_handle, "fasta")
                        count += 1
        logger.info(f"Combined {count} sequences (perl_compat order) to {output_fasta}")
        return count


def filter_trinity_blast(
    trinity_fasta: Union[str, Path],
    sample_name: str,
    database_dir: Optional[Union[str, Path]] = None,  # Ignored
    species: str = "mouse",  # Ignored
    hc_isotype: str = "IgG1",  # Ignored
    lc_isotype: str = "kappa",  # Ignored
    config: Optional[BLASTConfig] = None,
    perl_compat: bool = False,
    bait_sequences: Optional[dict[str, str]] = None,
) -> Path:
    """Convenience function to run BLAST filtering.

    Args:
        trinity_fasta: Path to Trinity.fasta
        sample_name: Sample name for output files
        database_dir: Ignored (kept for API compatibility)
        species: Ignored (kept for API compatibility)
        hc_isotype: Ignored (kept for API compatibility)
        lc_isotype: Ignored (kept for API compatibility)
        config: BLAST configuration
        perl_compat: If True, output contigs in Perl order
        bait_sequences: Optional override for bait sequences (from profile)

    Returns:
        Path to filtered FASTA file
    """
    filter = BLASTFilter(config=config)
    return filter.run(trinity_fasta, sample_name, perl_compat=perl_compat,
                      bait_sequences=bait_sequences)
