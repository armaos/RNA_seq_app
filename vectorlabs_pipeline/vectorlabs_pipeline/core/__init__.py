"""Core algorithms for antibody chain identification."""

from .translation import SixFrameTranslation, TranslatedFrame
from .orf_finder import ORFFinder, ORF
from .pattern_matching import VDomainMatcher, VDomainMatch, match_vdomain
from .signal_peptide import (
    SignalPeptideDetector,
    SignalPeptideResult,
    detect_signal_peptide,
)
from .species_detection import (
    SpeciesDetector,
    SpeciesDetectionResult,
    detect_species_isotype,
)
from .aggregation import (
    ChainAggregator,
    AggregatedChain,
    aggregate_chains,
)

__all__ = [
    "SixFrameTranslation",
    "TranslatedFrame",
    "ORFFinder",
    "ORF",
    "VDomainMatcher",
    "VDomainMatch",
    "match_vdomain",
    "SignalPeptideDetector",
    "SignalPeptideResult",
    "detect_signal_peptide",
    "SpeciesDetector",
    "SpeciesDetectionResult",
    "detect_species_isotype",
    "ChainAggregator",
    "AggregatedChain",
    "aggregate_chains",
]
