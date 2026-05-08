"""V-domain regex patterns for antibody chain identification.

These patterns are extracted from idChains.pl (lines 45-98) and detect
Heavy, Lambda, and Kappa chain V-domains in translated amino acid sequences.

Pattern Structure:
- Patterns are ordered by precedence: Heavy -> Lambda -> Kappa
- Within each type, more specific patterns come first (Complete, then SignalP, then Generic)
- Each pattern type has positive patterns (+) and negative filters (-)
- The ?P<VDom> named group captures the V-domain sequence

Pattern naming convention:
- 1_Hv_Complete: Heavy chain with complete signal peptide match
- 2_Hv_CMPNSP: Heavy chain complete match, no signal peptide
- 3_Hv_NTail: Heavy chain with N-terminal tail
- etc.
"""

from dataclasses import dataclass
from typing import Dict, List


@dataclass
class PatternSet:
    """A set of positive and negative patterns for a chain type."""

    chain_type: str  # "Heavy", "Lambda", or "Kappa"
    positive_patterns: Dict[str, str]  # name -> regex
    negative_patterns: Dict[str, str]  # name -> regex (exclusion filters)


# Heavy chain patterns (checked first)
HEAVY_PATTERNS = PatternSet(
    chain_type="Heavy",
    positive_patterns={
        # Complete match with signal peptide
        "1_Hv_Complete": (
            r"M.{16,21}[SGAC](?P<VDom>[QEDA][VISELA][QKTVLHN].{17,20}C.{8,19}?W"
            r".{55,64}?C.{4,28}?WG.G.{4}(VSA|VSS|VSL))"
        ),
        # Complete match, no signal peptide
        "2_Hv_CMPNSP": (
            r"(?P<VDom>[QEDA][VISELA][QKTVLHN].{17,20}?C.{8,19}?W"
            r".{55,64}?C.{4,28}?WG.G.{4}(VSA|VSS|VSL))"
        ),
        # N-terminal tail pattern
        "3_Hv_NTail": (
            r"M.{16,21}[SGAC](?P<VDom>[QEDA][VISELA][QKTVLHN].{17,20}C.{8,19}?W"
            r".{55,64}?C.{4,28}?WG.G.{7})"
        ),
        # Signal peptide pattern (less specific V-domain)
        "4_Hv_SignalP": (
            r"M.{16,21}[SGAC][SGAC](?P<VDom>.{20,22}?C.{8,19}?W"
            r".{55,64}?C.{4,28}?WG.G.{7})"
        ),
        # Generic heavy chain pattern
        "5_Hv_Generic": r"(?P<VDom>.{1,21}C.{8,19}?W.{55,64}?C.{4,30}?WG.G.{7})",
    },
    negative_patterns={
        # Reject if contains stop codon
        "1_No stop": r"\*",
        # Reject if more than 3 cysteines
        "2_3 C max": r".*?(C[^C.]*){4,}.*?",
    },
)

# Lambda chain patterns (checked second)
LAMBDA_PATTERNS = PatternSet(
    chain_type="Lambda",
    positive_patterns={
        # Complete Lambda with signal peptide
        "1_Lmb_Complete": (
            r"M.{16,21}[SGAC](?P<VDom>[QSDAEH][SAYLVI][VEAI].{17,19}C.{10,17}?W"
            r".{50,59}?C.{4,15}?FG.G..(LAVL|LTVL|VTVL|LTVT).)"
        ),
        # Signal peptide pattern
        "2_Lmb SignalP": (
            r"M.{16,21}[SGAC](?P<VDom>.{22}C.{10,17}?W"
            r".{50,59}?C.{4,15}?FG.G..(LAVL|LTVL|VTVL|LTVT).)"
        ),
        # Generic Lambda pattern
        "3_Lmb_Generic": (
            r"(?P<VDom>.{1,21}C.{10,17}?W.{50,59}?C.{4,15}?FG.G..(LAVL|LTVL|VTVL|LTVT).)"
        ),
    },
    negative_patterns={
        "1_No stop": r"\*",
        "2_3 C max": r".*?(C[^C.]*){4,}.*?",
    },
)

# Kappa chain patterns (checked last)
KAPPA_PATTERNS = PatternSet(
    chain_type="Kappa",
    positive_patterns={
        # Complete Kappa with signal peptide
        "1_Kap_Complete": (
            r"M.{16,21}[ACGS](?P<VDom>[DEQNAS][IVLTNQF][VQLEMKRA].{17,19}C"
            r".{10,17}?W.{50,59}?C.{4,15}?FG.G.{6})"
        ),
        # Complete match, no signal peptide
        "2_Kap_CMPNSP": (
            r"(?P<VDom>[DEQNAS][IVLTNQF][VQLEMKRA].{17,19}C"
            r".{10,17}?W.{50,59}?C.{4,15}?FG.G.{6})"
        ),
        # Signal peptide pattern
        "3_Kap SignalP": (
            r"M.{16,21}[SGAC](?P<VDom>.{21}C.{10,17}?W.{50,59}?C.{4,15}?FG.G.{6})"
        ),
        # Generic Kappa pattern
        "4_Kap_Generic": (
            r"(?P<VDom>.{1,21}C.{10,17}?W.{50,59}?C.{4,15}?FG.G.{6})"
        ),
    },
    negative_patterns={
        "1_No stop": r"\*",
        "2_3 C max": r".*?(C[^C.]*){4,}.*?",
    },
)

# Ordered list of all pattern sets (order determines precedence)
ALL_PATTERN_SETS: List[PatternSet] = [
    HEAVY_PATTERNS,
    LAMBDA_PATTERNS,
    KAPPA_PATTERNS,
]


def get_pattern_order() -> List[str]:
    """Get the ordered list of all pattern names.

    Returns pattern names in the order they should be tested:
    Heavy patterns first, then Lambda, then Kappa.
    """
    order = []
    for pattern_set in ALL_PATTERN_SETS:
        for name in sorted(pattern_set.positive_patterns.keys()):
            order.append(name)
    return order
