"""FASTA file I/O utilities.

Provides functions to read and write FASTA files, with support for
Trinity-style contig headers.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Union

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqRecord import SeqRecord


@dataclass
class FastaRecord:
    """A single FASTA record."""

    id: str  # Sequence ID (e.g., "TRINITY_DN1_c0_g1_i1")
    description: str  # Full header line
    sequence: str  # DNA/AA sequence


def read_fasta(path: Union[str, Path]) -> Iterator[FastaRecord]:
    """Read FASTA file and yield records.

    Args:
        path: Path to FASTA file

    Yields:
        FastaRecord objects for each sequence
    """
    path = Path(path)

    for record in SeqIO.parse(str(path), "fasta"):
        yield FastaRecord(
            id=record.id,
            description=record.description,
            sequence=str(record.seq),
        )


def read_fasta_to_dict(path: Union[str, Path]) -> dict[str, FastaRecord]:
    """Read FASTA file into a dictionary keyed by ID.

    Args:
        path: Path to FASTA file

    Returns:
        Dictionary mapping sequence IDs to FastaRecord objects
    """
    return {record.id: record for record in read_fasta(path)}


def write_fasta(
    records: list[FastaRecord], path: Union[str, Path], wrap: int = 80
) -> None:
    """Write FASTA records to file.

    Args:
        records: List of FastaRecord objects
        path: Output file path
        wrap: Line length for sequence wrapping (0 for no wrap)
    """
    path = Path(path)

    seq_records = []
    for record in records:
        seq_record = SeqRecord(
            Seq(record.sequence),
            id=record.id,
            description=record.description,
        )
        seq_records.append(seq_record)

    with open(path, "w") as handle:
        SeqIO.write(seq_records, handle, "fasta")


def parse_trinity_header(header: str) -> dict:
    """Parse Trinity-style FASTA header.

    Example header:
    >TRINITY_DN1_c0_g1_i1 len=1234 path=[1:0-100 2:101-200]

    Args:
        header: Full header string (with or without >)

    Returns:
        Dictionary with parsed components
    """
    header = header.lstrip(">")
    parts = header.split()

    result = {"id": parts[0]}

    for part in parts[1:]:
        if "=" in part:
            key, value = part.split("=", 1)
            result[key] = value

    # Extract Trinity components from ID
    # Format: TRINITY_DN{number}_c{number}_g{number}_i{number}
    id_parts = result["id"].split("_")
    if len(id_parts) >= 5 and id_parts[0] == "TRINITY":
        result["dn"] = id_parts[1]  # DN number
        result["component"] = id_parts[2]  # c number
        result["gene"] = id_parts[3]  # g number
        result["isoform"] = id_parts[4]  # i number

    return result


def get_contig_id(record: FastaRecord) -> str:
    """Extract the contig ID from a FASTA record.

    For Trinity output, this is typically the full ID like
    "TRINITY_DN1_c0_g1_i1".

    Args:
        record: FastaRecord object

    Returns:
        Contig ID string
    """
    return record.id
