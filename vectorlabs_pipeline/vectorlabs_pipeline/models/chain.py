"""Data models for antibody chain identification.

These models represent the core data structures used throughout the pipeline
for tracking identified antibody chains, V-domains, signal peptides, etc.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class ChainType(Enum):
    """Antibody chain types."""

    HEAVY = "Heavy"
    LAMBDA = "Lambda"
    KAPPA = "Kappa"
    UNKNOWN = "Unknown"

    @classmethod
    def from_match_type(cls, match_type: str) -> "ChainType":
        """Derive chain type from match pattern name.

        Args:
            match_type: Pattern name like "1_Hv_Complete" or "2_Lmb_Complete"

        Returns:
            Corresponding ChainType
        """
        match_lower = match_type.lower()
        if "hv" in match_lower or "heavy" in match_lower:
            return cls.HEAVY
        elif "lmb" in match_lower or "lambda" in match_lower:
            return cls.LAMBDA
        elif "kap" in match_lower or "kappa" in match_lower:
            return cls.KAPPA
        return cls.UNKNOWN


@dataclass
class VDomain:
    """Variable domain of an antibody chain."""

    aa_seq: str
    dna_seq: str
    start_aa: int  # 0-based position in translated frame
    end_aa: int  # 0-based end position (exclusive)

    @property
    def length(self) -> int:
        """Length of V-domain in amino acids."""
        return self.end_aa - self.start_aa


@dataclass
class SignalPeptide:
    """Signal peptide preceding the V-domain."""

    aa_seq: str
    dna_seq: str
    start_aa: int
    end_aa: int

    @property
    def length(self) -> int:
        """Length of signal peptide in amino acids."""
        return self.end_aa - self.start_aa


@dataclass
class ConstantDomain:
    """Constant domain following the V-domain."""

    aa_seq: str
    dna_seq: str
    start_aa: int
    end_aa: int

    @property
    def length(self) -> int:
        """Length of constant domain in amino acids."""
        return self.end_aa - self.start_aa


@dataclass
class ORF:
    """Open reading frame containing the antibody chain."""

    aa_seq: str
    dna_seq: str
    start_aa: int
    end_aa: int

    @property
    def length(self) -> int:
        """Length of ORF in amino acids."""
        return self.end_aa - self.start_aa


@dataclass
class Chain:
    """A complete identified antibody chain.

    This is the primary data structure returned by the chain identification
    process, containing all components and metadata for a single chain.
    """

    # Identification
    contig_id: str
    match_index: int
    match_type: str  # e.g., "1_Hv_Complete", "2_Lmb_SignalP"

    # Expression value (from RSEM)
    expression: float

    # Frame information
    frame: int  # 0, 1, or 2
    strand: str  # "F" or "R"

    # Core components
    v_domain: VDomain
    orf: ORF
    signal_peptide: Optional[SignalPeptide] = None
    constant_domain: Optional[ConstantDomain] = None

    # Species/isotype detection
    species: str = "Species_UNK"
    isotype: str = "IsoType_UNK"

    @property
    def chain_type(self) -> ChainType:
        """Derive chain type from match pattern."""
        return ChainType.from_match_type(self.match_type)

    @property
    def frame_strand(self) -> str:
        """Return combined frame_strand identifier."""
        return f"{self.frame}_{self.strand}"

    @property
    def has_signal_peptide(self) -> bool:
        """Whether a signal peptide was detected."""
        return self.signal_peptide is not None and self.signal_peptide.aa_seq != ""

    @property
    def has_constant_domain(self) -> bool:
        """Whether a constant domain was detected."""
        return (
            self.constant_domain is not None and self.constant_domain.aa_seq != ""
        )


@dataclass
class ChainGroup:
    """Group of chains with identical V-domain sequences.

    Used during aggregation/summarization phase.
    """

    v_domain_seq: str
    chains: list[Chain] = field(default_factory=list)

    @property
    def total_expression(self) -> float:
        """Sum of expression values for all chains in group."""
        return sum(c.expression for c in self.chains if c.expression >= 0)

    @property
    def representative(self) -> Optional[Chain]:
        """Get representative chain (longest constant domain)."""
        if not self.chains:
            return None

        def cd_length(c: Chain) -> int:
            if c.constant_domain:
                return len(c.constant_domain.aa_seq)
            return 0

        return max(self.chains, key=cd_length)

    @property
    def chain_type(self) -> ChainType:
        """Chain type of this group (from first chain)."""
        if self.chains:
            return self.chains[0].chain_type
        return ChainType.UNKNOWN
