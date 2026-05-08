"""Chain result file reader.

Reads chain identification output files back into Chain objects.
"""

from pathlib import Path
from typing import Union

from ..models.chain import (
    Chain,
    VDomain,
    SignalPeptide,
    ConstantDomain,
    ORF as ORFModel,
)


def read_chains_file(path: Union[str, Path]) -> list[Chain]:
    """Read chains from a chain output file, auto-detecting format.

    Supports both:
    - 19-column idChains intermediate format (from id-chains command)
    - 18-column summary format (from summarise command)

    Auto-detects format from the header line or column count.

    Args:
        path: Path to chains file

    Returns:
        List of Chain objects
    """
    chains = []
    path = Path(path)
    use_idchains_format = None

    with open(path, "r") as f:
        for line in f:
            line = line.strip()

            # Skip empty lines and debug lines
            if not line or line.startswith("D:"):
                continue

            # Detect format from header
            if line.startswith("#"):
                if "Match Index" in line and "Contig ID" in line:
                    use_idchains_format = True
                else:
                    use_idchains_format = False
                continue

            fields = line.split("\t")

            # Auto-detect from column count if no header
            if use_idchains_format is None:
                use_idchains_format = len(fields) >= 19

            if use_idchains_format:
                if len(fields) < 19:
                    continue
                try:
                    chain = parse_idchains_row(fields)
                    chains.append(chain)
                except (ValueError, IndexError):
                    continue
            else:
                if len(fields) < 18:
                    continue
                try:
                    chain = parse_chain_row(fields)
                    chains.append(chain)
                except (ValueError, IndexError):
                    continue

    return chains


def parse_chain_row(fields: list[str]) -> Chain:
    """Parse a single row into a Chain object.

    Args:
        fields: List of tab-separated field values

    Returns:
        Chain object

    Raises:
        ValueError: If fields cannot be parsed
    """
    # Fields order (from output_writer):
    # 0: sample_name, 1: chain_type, 2: match_type, 3: expression
    # 4: v_domain_seq, 5: species, 6: isotype, 7: frame_strand
    # 8: sp_start, 9: v_start, 10: v_end
    # 11: sp_aa, 12: cd_aa, 13: sp_dna, 14: v_dna, 15: cd_dna
    # 16: orf_aa, 17: orf_dna

    # Parse frame and strand
    frame_strand = fields[7]
    if "_" in frame_strand:
        frame_str, strand = frame_strand.split("_")
        frame = int(frame_str)
    else:
        frame = 0
        strand = "F"

    # Parse expression
    try:
        expression = float(fields[3].strip())
    except ValueError:
        expression = -1.0

    # Parse positions
    try:
        v_start = int(fields[9]) if fields[9] else 0
        v_end = int(fields[10]) if fields[10] else 0
    except ValueError:
        v_start = 0
        v_end = 0

    # Create V-domain
    v_domain = VDomain(
        aa_seq=fields[4],
        dna_seq=fields[14],
        start_aa=v_start,
        end_aa=v_end,
    )

    # Create ORF
    orf = ORFModel(
        aa_seq=fields[16],
        dna_seq=fields[17],
        start_aa=0,
        end_aa=len(fields[16]) if fields[16] else 0,
    )

    # Create signal peptide if present
    signal_peptide = None
    if fields[11]:  # SP AA sequence
        try:
            sp_start = int(fields[8]) if fields[8] else 0
        except ValueError:
            sp_start = 0

        signal_peptide = SignalPeptide(
            aa_seq=fields[11],
            dna_seq=fields[13],
            start_aa=sp_start,
            end_aa=sp_start + len(fields[11]),
        )

    # Create constant domain if present
    constant_domain = None
    if fields[12]:  # CD AA sequence
        constant_domain = ConstantDomain(
            aa_seq=fields[12],
            dna_seq=fields[15],
            start_aa=v_end,
            end_aa=v_end + len(fields[12]),
        )

    # Create chain
    # Note: contig_id is not in the output format, use match_type as identifier
    return Chain(
        contig_id=f"{fields[1]}_{fields[2]}",  # chain_type_match_type
        match_index=0,
        match_type=fields[2],
        expression=expression,
        frame=frame,
        strand=strand,
        v_domain=v_domain,
        orf=orf,
        signal_peptide=signal_peptide,
        constant_domain=constant_domain,
        species=fields[5],
        isotype=fields[6],
    )


def parse_idchains_row(fields: list[str]) -> Chain:
    """Parse a 19-column idChains intermediate row into a Chain object.

    Args:
        fields: List of tab-separated field values

    Returns:
        Chain object

    Raises:
        ValueError: If fields cannot be parsed
    """
    # Fields order (from output_writer IDCHAINS_HEADERS):
    # 0: Match Index, 1: Contig ID, 2: Match Type, 3: Expression
    # 4: V-Dom AA Seq, 5: V-Dom Start, 6: V-Dom End
    # 7: ORF AA Sequence, 8: ORF DNA Sequence
    # 9: Signal P Start, 10: Signal P AA, 11: Signal P DNA
    # 12: V-Dom DNA, 13: Constant Domain AA, 14: Constant Domain DNA
    # 15: Species, 16: IsoType
    # 17: Frame, 18: Strand

    # Parse expression
    try:
        expression = float(fields[3].strip())
    except ValueError:
        expression = -1.0

    # Parse frame and strand
    frame = int(fields[17])
    strand = fields[18]

    # Parse positions
    try:
        v_start = int(fields[5]) if fields[5] else 0
        v_end = int(fields[6]) if fields[6] else 0
    except ValueError:
        v_start = 0
        v_end = 0

    # Parse match index
    try:
        match_index = int(fields[0])
    except ValueError:
        match_index = 0

    # Create V-domain
    v_domain = VDomain(
        aa_seq=fields[4],
        dna_seq=fields[12],
        start_aa=v_start,
        end_aa=v_end,
    )

    # Create ORF
    orf = ORFModel(
        aa_seq=fields[7],
        dna_seq=fields[8],
        start_aa=0,
        end_aa=len(fields[7]) if fields[7] else 0,
    )

    # Create signal peptide if present
    signal_peptide = None
    if fields[10]:  # SP AA sequence
        try:
            sp_start = int(fields[9]) if fields[9] else 0
        except ValueError:
            sp_start = 0

        signal_peptide = SignalPeptide(
            aa_seq=fields[10],
            dna_seq=fields[11],
            start_aa=sp_start,
            end_aa=sp_start + len(fields[10]),
        )

    # Create constant domain if present
    constant_domain = None
    if fields[13]:  # CD AA sequence
        constant_domain = ConstantDomain(
            aa_seq=fields[13],
            dna_seq=fields[14],
            start_aa=v_end,
            end_aa=v_end + len(fields[13]),
        )

    return Chain(
        contig_id=fields[1],
        match_index=match_index,
        match_type=fields[2],
        expression=expression,
        frame=frame,
        strand=strand,
        v_domain=v_domain,
        orf=orf,
        signal_peptide=signal_peptide,
        constant_domain=constant_domain,
        species=fields[15],
        isotype=fields[16],
    )
