"""Summarization step - aggregates chain results.

This module implements the summarization logic that groups chains by
V-domain and produces the final summary output. It is the Python
equivalent of summariseChains.pl.

PERL COMPATIBILITY NOTES:
- After the chain summary rows, Perl pads with blank lines to reach
  row 5000, then appends the contents of BlastContigs.table verbatim.
  This is an agreed convention for downstream processing (Ian's spreadsheet).
"""

from pathlib import Path
from typing import Optional, Union
import logging
import sys

from ..core.aggregation import ChainAggregator, AggregatedChain
from ..models.chain import Chain, ChainType
from ..io.output_writer import OUTPUT_HEADERS

logger = logging.getLogger(__name__)


def format_expression(expression: float) -> str:
    """Format expression value like Perl's sprintf("%-7.2f")."""
    if expression < 0:
        return "-1"
    return f"{expression:<7.2f}"


class ChainSummariser:
    def __init__(self):
        self.aggregator = ChainAggregator()

    def summarise(self, chains: list[Chain], sample_name: str) -> list[dict]:
        aggregated = self.aggregator.aggregate_and_sort(chains)

        rows = []
        chain_indices: dict[str, int] = {}

        for agg in aggregated:
            chain_tag = agg.chain_tag
            chain_indices[chain_tag] = chain_indices.get(chain_tag, 0) + 1
            chain_label = f"{chain_tag}_{chain_indices[chain_tag]}"

            rep = agg.representative
            row = self._build_row(agg, rep, sample_name, chain_label)
            rows.append(row)

        return rows

    def _build_row(self, agg, rep, sample_name, chain_label) -> dict:
        sp_start = ""
        sp_aa = ""
        sp_dna = ""
        if rep.signal_peptide:
            sp_start = str(rep.signal_peptide.start_aa)
            sp_aa = rep.signal_peptide.aa_seq
            sp_dna = rep.signal_peptide.dna_seq

        cd_aa = ""
        cd_dna = ""
        if rep.constant_domain:
            cd_aa = rep.constant_domain.aa_seq
            cd_dna = rep.constant_domain.dna_seq

        return {
            "sample_name": sample_name,
            "chain_type": chain_label,
            "match_type": rep.match_type,
            "expression": format_expression(agg.total_expression),
            "v_domain_seq": agg.v_domain_seq,
            "species": rep.species,
            "isotype": rep.isotype,
            "frame_strand": rep.frame_strand,
            "sp_start": sp_start,
            "v_start": str(rep.v_domain.start_aa),
            "v_end": str(rep.v_domain.end_aa),
            "sp_aa": sp_aa,
            "cd_aa": cd_aa,
            "sp_dna": sp_dna,
            "v_dna": rep.v_domain.dna_seq,
            "cd_dna": cd_dna,
            "orf_aa": rep.orf.aa_seq,
            "orf_dna": rep.orf.dna_seq,
        }

    def write(self, rows, output=None, include_header=True,
              work_dir=None) -> None:
        """Write summary output.

        Args:
            rows: List of row dicts from summarise()
            output: Output file path, file handle, or None for stdout
            include_header: Whether to write the header line
            work_dir: Working directory to look for BlastContigs.table
        """
        close_handle = False
        if output is None:
            handle = sys.stdout
        elif isinstance(output, (str, Path)):
            handle = open(output, "w")
            close_handle = True
        else:
            handle = output

        try:
            if include_header:
                handle.write("#" + "\t".join(OUTPUT_HEADERS) + "\n")

            for row in rows:
                line = "\t".join([
                    row["sample_name"], row["chain_type"], row["match_type"],
                    row["expression"], row["v_domain_seq"], row["species"],
                    row["isotype"], row["frame_strand"], row["sp_start"],
                    row["v_start"], row["v_end"], row["sp_aa"], row["cd_aa"],
                    row["sp_dna"], row["v_dna"], row["cd_dna"],
                    row["orf_aa"], row["orf_dna"],
                ])
                handle.write(line + "\n")

            # Append BlastContigs.table with 5000-line padding
            # (matches Perl summariseChains.pl lines 303-318)
            self._append_blast_table(handle, len(rows), work_dir)

        finally:
            if close_handle:
                handle.close()

    def _append_blast_table(self, handle, num_rows: int,
                            work_dir: Optional[Union[str, Path]]) -> None:
        """Append BlastContigs.table after 5000-line padding.

        Perl convention: chain results are followed by blank lines to
        pad to row 5000, then BlastContigs.table contents are appended.
        """
        if work_dir is None:
            return

        work_dir = Path(work_dir)
        blast_table = work_dir / "BlastContigs.table"

        if not blast_table.exists():
            logger.warning(f"BlastContigs.table not found at {blast_table}")
            return

        # Pad to row 5000 (subtract header + data rows)
        padding_lines = 5000 - num_rows - 2
        if padding_lines > 0:
            handle.write("\n" * padding_lines)

        # Append BlastContigs.table verbatim
        with open(blast_table, "r") as bt:
            for line in bt:
                handle.write(line)

        logger.info(f"Appended BlastContigs.table to summary output")


def summarise_chains(chains, sample_name, output=None,
                     work_dir=None) -> list[dict]:
    summariser = ChainSummariser()
    rows = summariser.summarise(chains, sample_name)

    if output:
        summariser.write(rows, output, work_dir=work_dir)

    return rows
