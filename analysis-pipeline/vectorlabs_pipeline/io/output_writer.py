"""Output file writers for chain identification results.

Produces TSV output matching the Perl pipeline format for compatibility
and comparison.

Two output formats:
1. idChains intermediate format (19 columns) - matches Perl idChains.pl output
2. Summary format (18 columns) - matches Perl summariseChains.pl output
"""

from pathlib import Path
from typing import Optional, Union, TextIO
import sys

from ..models.chain import Chain, ChainType


# Summary output headers (18 columns - summariseChains.pl format)
OUTPUT_HEADERS = [
    "Sample Name", "Chain Type", "Match Type", "Expression",
    "V-Domain Sequence", "Det. Species", "Det. IsoType", "Frame_Strand",
    "SP Start AA", "V-Dom Start AA", "V-Dom End AA",
    "SP AA", "Constant Dom AA", "SP DNA", "V-Dom DNA", "Constant Dom DNA",
    "ORF AA Seq", "ORF DNA Seq",
]

# idChains intermediate headers (19 columns - idChains.pl format)
IDCHAINS_HEADERS = [
    "Match Index", "Contig ID",
    "Match Type", "Expression",
    "V-Dom AA Seq", "V-Dom Start", "V-Dom End",
    "ORF AA Sequence", "ORF DNA Sequence",
    "Signal P Start", "Signal P AA", "Signal P DNA",
    "V-Dom DNA", "Constant Domain AA", "Constant Domain DNA",
    "Species", "IsoType",
    "Frame", "Strand",
]


def format_expression(expression: float) -> str:
    if expression < 0:
        return "-1"
    return f"{expression:<7.2f}"


def format_chain_type(chain: Chain, index: int) -> str:
    chain_type = chain.chain_type
    if chain_type == ChainType.HEAVY:
        return f"Heavy_{index}"
    elif chain_type in (ChainType.KAPPA, ChainType.LAMBDA):
        return f"Light_{index}"
    else:
        return f"Unknown_{index}"


def chain_to_row(chain: Chain, sample_name: str, chain_type_label: str) -> list[str]:
    """Convert chain to 18-column summary row."""
    sp_start = ""
    sp_aa = ""
    sp_dna = ""
    if chain.signal_peptide:
        sp_start = str(chain.signal_peptide.start_aa)
        sp_aa = chain.signal_peptide.aa_seq
        sp_dna = chain.signal_peptide.dna_seq

    cd_aa = ""
    cd_dna = ""
    if chain.constant_domain:
        cd_aa = chain.constant_domain.aa_seq
        cd_dna = chain.constant_domain.dna_seq

    return [
        sample_name, chain_type_label, chain.match_type,
        format_expression(chain.expression),
        chain.v_domain.aa_seq, chain.species, chain.isotype, chain.frame_strand,
        sp_start, str(chain.v_domain.start_aa), str(chain.v_domain.end_aa),
        sp_aa, cd_aa, sp_dna, chain.v_domain.dna_seq, cd_dna,
        chain.orf.aa_seq, chain.orf.dna_seq,
    ]


def chain_to_idchains_row(chain: Chain) -> list[str]:
    """Convert chain to 19-column idChains intermediate row.

    This matches the Perl idChains.pl output format with separate
    Match Index, Frame, and Strand columns.
    """
    sp_start = ""
    sp_aa = ""
    sp_dna = ""
    if chain.signal_peptide:
        sp_start = str(chain.signal_peptide.start_aa)
        sp_aa = chain.signal_peptide.aa_seq
        sp_dna = chain.signal_peptide.dna_seq

    cd_aa = ""
    cd_dna = ""
    if chain.constant_domain:
        cd_aa = chain.constant_domain.aa_seq
        cd_dna = chain.constant_domain.dna_seq

    return [
        str(chain.match_index), chain.contig_id,
        chain.match_type,
        format_expression(chain.expression),
        chain.v_domain.aa_seq, str(chain.v_domain.start_aa), str(chain.v_domain.end_aa),
        chain.orf.aa_seq, chain.orf.dna_seq,
        sp_start, sp_aa, sp_dna,
        chain.v_domain.dna_seq, cd_aa, cd_dna,
        chain.species, chain.isotype,
        str(chain.frame), chain.strand,
    ]


class ChainResultWriter:
    """Writes chain results in either summary (18-col) or idChains (19-col) format."""

    def __init__(self, path=None, sample_name="Sample", file_handle=None):
        self.sample_name = sample_name
        self._heavy_count = 0
        self._light_count = 0
        self._owned_handle = False

        if path:
            self._handle = open(Path(path), "w")
            self._owned_handle = True
        elif file_handle:
            self._handle = file_handle
        else:
            self._handle = sys.stdout

    def write_header(self, prefix="#") -> None:
        """Write 18-column summary header."""
        line = prefix + "\t".join(OUTPUT_HEADERS)
        self._handle.write(line + "\n")

    def write_idchains_header(self, prefix="#") -> None:
        """Write 19-column idChains intermediate header."""
        line = prefix + "\t".join(IDCHAINS_HEADERS)
        self._handle.write(line + "\n")

    def write_chain(self, chain: Chain) -> None:
        """Write chain in 18-column summary format."""
        if chain.chain_type == ChainType.HEAVY:
            self._heavy_count += 1
            type_label = f"Heavy_{self._heavy_count}"
        else:
            self._light_count += 1
            type_label = f"Light_{self._light_count}"

        row = chain_to_row(chain, self.sample_name, type_label)
        line = "\t".join(row)
        self._handle.write(line + "\n")

    def write_chain_idchains(self, chain: Chain) -> None:
        """Write chain in 19-column idChains intermediate format."""
        row = chain_to_idchains_row(chain)
        line = "\t".join(row)
        self._handle.write(line + "\n")

    def write_chains(self, chains: list[Chain]) -> int:
        for chain in chains:
            self.write_chain(chain)
        return len(chains)

    def write_chains_idchains(self, chains: list[Chain]) -> int:
        """Write all chains in 19-column idChains format."""
        for chain in chains:
            self.write_chain_idchains(chain)
        return len(chains)

    def close(self) -> None:
        if self._owned_handle:
            self._handle.close()

    def __enter__(self) -> "ChainResultWriter":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


def write_chains_tsv(chains, path, sample_name, include_header=True) -> int:
    with ChainResultWriter(path, sample_name) as writer:
        if include_header:
            writer.write_header()
        return writer.write_chains(chains)
