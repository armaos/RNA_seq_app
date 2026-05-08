"""Signal peptide detection for antibody chains.

Searches upstream of the V-domain for a signal peptide starting with
methionine (M) and meeting length constraints.

PERL COMPATIBILITY NOTES:
- The actual Perl runtime constants are SP_START_POINT=18, SP_MAX_LENGTH=30,
  SP_MIN_LENGTH=16 (defined at module scope in idChains.pl lines 116-117).
  The Perl docstring inside adjustSignalP mentions different values (10/26/4)
  but those are never used at runtime.
- The Perl stop codon check uses m/\\\\*/ which matches zero or more literal
  backslashes, NOT actual stop codons (*). This means the stop codon filter
  is effectively disabled in Perl - signal peptides are never rejected for
  containing stop codons.
- In --perl-compat mode, we reproduce this bug by skipping the stop codon check.
- In default mode, we properly check for stop codons.
"""

from dataclasses import dataclass
from typing import Optional


# Signal peptide search parameters - actual Perl runtime values
# (from idChains.pl lines 116-117: $SPSTARTPOINT=18; $SPMAXLENGTH=30; $SPMINLENGTH=16)
SP_START_POINT = 18  # Start search this many AAs before V-domain start
SP_MAX_LENGTH = 30   # Maximum signal peptide length
SP_MIN_LENGTH = 16   # Minimum signal peptide length

STOP_CODON = "*"


@dataclass
class SignalPeptideResult:
    """Result of signal peptide detection."""

    aa_seq: str  # Signal peptide amino acid sequence
    start: int  # 0-based start position in the full sequence
    end: int  # 0-based end position (exclusive)

    @property
    def length(self) -> int:
        return len(self.aa_seq)


class SignalPeptideDetector:
    """Detect signal peptides upstream of V-domains.

    Parameters:
        start_point: How many AAs before V-domain to start searching
        max_length: Maximum allowed signal peptide length
        min_length: Minimum allowed signal peptide length
        perl_compat: If True, disable stop codon check (matches Perl behavior)
    """

    def __init__(
        self,
        start_point: int = SP_START_POINT,
        max_length: int = SP_MAX_LENGTH,
        min_length: int = SP_MIN_LENGTH,
        perl_compat: bool = False,
    ):
        self.start_point = start_point
        self.max_length = max_length
        self.min_length = min_length
        self.perl_compat = perl_compat

    def detect(
        self, aa_sequence: str, vdom_start: int
    ) -> Optional[SignalPeptideResult]:
        """Detect signal peptide upstream of V-domain.

        Searches for a methionine (M) that could start a signal peptide
        leading to the V-domain. Tries shorter candidates first (closer
        to V-domain), then longer ones.
        """
        if vdom_start - self.start_point < 0:
            return None

        upstream_seq = aa_sequence[: vdom_start + 1]
        index0_point = len(upstream_seq) - self.start_point
        search_range = self.max_length - self.min_length

        for offset in range(search_range + 1):
            result = self._try_shorter(upstream_seq, index0_point, offset)
            if result:
                return result

            result = self._try_longer(upstream_seq, index0_point, offset)
            if result:
                return result

        return None

    def _try_shorter(
        self, upstream_seq: str, index0_point: int, offset: int
    ) -> Optional[SignalPeptideResult]:
        min_search_pos = index0_point + offset
        search_string = upstream_seq[min_search_pos:]

        if len(search_string) >= self.min_length:
            if self._is_valid_signal_peptide(search_string):
                sp_seq = search_string[:-1]
                return SignalPeptideResult(
                    aa_seq=sp_seq,
                    start=min_search_pos,
                    end=min_search_pos + len(sp_seq),
                )

        return None

    def _try_longer(
        self, upstream_seq: str, index0_point: int, offset: int
    ) -> Optional[SignalPeptideResult]:
        max_search_pos = index0_point - offset
        if max_search_pos <= 0:
            return None

        search_string = upstream_seq[max_search_pos:]

        if len(search_string) <= self.max_length:
            if self._is_valid_signal_peptide(search_string):
                sp_seq = search_string[:-1]
                return SignalPeptideResult(
                    aa_seq=sp_seq,
                    start=max_search_pos,
                    end=max_search_pos + len(sp_seq),
                )

        return None

    def _is_valid_signal_peptide(self, candidate: str) -> bool:
        """Check if a candidate sequence is a valid signal peptide.

        The Perl stop codon check uses a regex that effectively does not
        filter stop codons, so all M-starting candidates pass. In
        perl_compat mode we match this behavior by skipping the check.
        """
        if not candidate:
            return False

        # Must start with methionine
        if candidate[0] != "M":
            return False

        if not self.perl_compat:
            # Correct behavior: reject candidates containing stop codons
            if STOP_CODON in candidate:
                return False

        # In perl_compat mode, skip stop codon check (matches Perl behavior)
        return True


_default_detector: Optional[SignalPeptideDetector] = None


def get_detector(perl_compat: bool = False) -> SignalPeptideDetector:
    global _default_detector
    if _default_detector is None or _default_detector.perl_compat != perl_compat:
        _default_detector = SignalPeptideDetector(perl_compat=perl_compat)
    return _default_detector


def detect_signal_peptide(
    aa_sequence: str, vdom_start: int, perl_compat: bool = False
) -> Optional[SignalPeptideResult]:
    return get_detector(perl_compat).detect(aa_sequence, vdom_start)
