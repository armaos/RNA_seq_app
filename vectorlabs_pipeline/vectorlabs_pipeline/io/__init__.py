"""I/O utilities for pipeline data formats."""

from .fasta import (
    FastaRecord,
    read_fasta,
    read_fasta_to_dict,
    write_fasta,
    parse_trinity_header,
    get_contig_id,
)
from .rsem_parser import (
    RSEMResult,
    RSEMLoader,
    parse_rsem_file,
    get_expression,
)
from .output_writer import (
    ChainResultWriter,
    chain_to_row,
    write_chains_tsv,
    OUTPUT_HEADERS,
)
from .chain_reader import read_chains_file, parse_chain_row

__all__ = [
    # FASTA
    "FastaRecord",
    "read_fasta",
    "read_fasta_to_dict",
    "write_fasta",
    "parse_trinity_header",
    "get_contig_id",
    # RSEM
    "RSEMResult",
    "RSEMLoader",
    "parse_rsem_file",
    "get_expression",
    # Output
    "ChainResultWriter",
    "chain_to_row",
    "write_chains_tsv",
    "OUTPUT_HEADERS",
    # Chain reader
    "read_chains_file",
    "parse_chain_row",
]
