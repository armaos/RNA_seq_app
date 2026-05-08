"""V-domain pattern matching for antibody chain identification.

Matches amino acid sequences against hierarchical patterns to identify
Heavy, Lambda, and Kappa chain V-domains.
"""

import re
from dataclasses import dataclass
from typing import Optional, Tuple

from ..patterns.vdomain_patterns import (
    ALL_PATTERN_SETS,
    PatternSet,
)


@dataclass
class VDomainMatch:
    """Result of a successful V-domain pattern match."""

    aa_seq: str  # The matched V-domain amino acid sequence
    start: int  # 0-based start position in the tested sequence
    end: int  # 0-based end position (exclusive)
    pattern_name: str  # Name of the matching pattern (e.g., "1_Hv_Complete")
    chain_type: str  # "Heavy", "Lambda", or "Kappa"

    @property
    def length(self) -> int:
        """Length of matched V-domain in amino acids."""
        return self.end - self.start


class VDomainMatcher:
    """Match amino acid sequences against V-domain patterns.

    Patterns are tested in order of precedence:
    1. Heavy chain patterns (most specific first)
    2. Lambda chain patterns
    3. Kappa chain patterns

    First match wins - once a pattern matches and passes negative filters,
    no further patterns are tested.

    Usage:
        >>> matcher = VDomainMatcher()
        >>> result = matcher.match("MKLVFIFLLQVQLVQSGAEV...")
        >>> if result:
        ...     print(f"Found {result.chain_type} at {result.start}-{result.end}")
    """

    def __init__(self, pattern_sets: Optional[list[PatternSet]] = None):
        """Initialize matcher with pattern sets.

        Args:
            pattern_sets: Optional list of PatternSet objects. If None, uses
                the default patterns from vdomain_patterns.py
        """
        self._pattern_sets = pattern_sets or ALL_PATTERN_SETS
        self._compiled_patterns: dict[str, Tuple[PatternSet, str, re.Pattern]] = {}
        self._compile_patterns()

    def _compile_patterns(self) -> None:
        """Pre-compile all regex patterns for performance."""
        for pattern_set in self._pattern_sets:
            for name in sorted(pattern_set.positive_patterns.keys()):
                regex = pattern_set.positive_patterns[name]
                compiled = re.compile(regex)
                self._compiled_patterns[name] = (pattern_set, regex, compiled)

    def match(self, aa_sequence: str) -> Optional[VDomainMatch]:
        """Match an amino acid sequence against all V-domain patterns.

        Tests patterns in order of precedence (Heavy -> Lambda -> Kappa).
        Returns the first match that passes negative filters.

        Args:
            aa_sequence: Amino acid sequence to test

        Returns:
            VDomainMatch if a pattern matches, None otherwise
        """
        if not aa_sequence:
            return None

        # Test each pattern set in order
        for pattern_set in self._pattern_sets:
            result = self._match_pattern_set(aa_sequence, pattern_set)
            if result:
                return result

        return None

    def _match_pattern_set(
        self, aa_sequence: str, pattern_set: PatternSet
    ) -> Optional[VDomainMatch]:
        """Test a sequence against all patterns in a pattern set.

        Args:
            aa_sequence: Sequence to test
            pattern_set: PatternSet containing positive and negative patterns

        Returns:
            VDomainMatch if successful, None otherwise
        """
        # Test positive patterns in sorted order (precedence)
        for name in sorted(pattern_set.positive_patterns.keys()):
            _, _, compiled = self._compiled_patterns[name]

            match = compiled.search(aa_sequence)
            if match:
                # Extract the VDom named group
                try:
                    vdom_seq = match.group("VDom")
                except IndexError:
                    # Pattern doesn't have VDom group, skip
                    continue

                if not vdom_seq:
                    continue

                # Find the position of the V-domain in the original sequence
                start, end = self._find_vdom_position(vdom_seq, aa_sequence)
                if start == -1:
                    continue

                # Test negative filters against the matched V-domain
                if self._passes_negative_filters(vdom_seq, pattern_set):
                    return VDomainMatch(
                        aa_seq=vdom_seq,
                        start=start,
                        end=end,
                        pattern_name=name,
                        chain_type=pattern_set.chain_type,
                    )

        return None

    def _find_vdom_position(
        self, vdom_seq: str, full_sequence: str
    ) -> Tuple[int, int]:
        """Find the position of V-domain in the full sequence.

        Uses simple string search (like Perl's index function).

        Args:
            vdom_seq: The V-domain sequence to locate
            full_sequence: The full amino acid sequence

        Returns:
            Tuple of (start, end) positions, or (-1, -1) if not found
        """
        start = full_sequence.find(vdom_seq)
        if start == -1:
            return -1, -1
        end = start + len(vdom_seq)
        return start, end

    def _passes_negative_filters(
        self, vdom_seq: str, pattern_set: PatternSet
    ) -> bool:
        """Check if V-domain passes all negative filters.

        Negative patterns are tested against the matched V-domain only,
        not the full sequence.

        Args:
            vdom_seq: The matched V-domain sequence
            pattern_set: PatternSet containing negative patterns

        Returns:
            True if all negative filters pass (none match), False otherwise
        """
        for regex in pattern_set.negative_patterns.values():
            if re.search(regex, vdom_seq):
                return False
        return True

    def match_all(self, aa_sequence: str) -> list[VDomainMatch]:
        """Find all V-domain matches in a sequence (not just first).

        Note: This is not typically used - the pipeline uses first-match-wins.
        Provided for testing and analysis.

        Args:
            aa_sequence: Sequence to test

        Returns:
            List of all matches (may be empty)
        """
        matches = []
        if not aa_sequence:
            return matches

        for pattern_set in self._pattern_sets:
            for name in sorted(pattern_set.positive_patterns.keys()):
                _, _, compiled = self._compiled_patterns[name]

                for match in compiled.finditer(aa_sequence):
                    try:
                        vdom_seq = match.group("VDom")
                    except IndexError:
                        continue

                    if not vdom_seq:
                        continue

                    start, end = self._find_vdom_position(vdom_seq, aa_sequence)
                    if start == -1:
                        continue

                    if self._passes_negative_filters(vdom_seq, pattern_set):
                        matches.append(
                            VDomainMatch(
                                aa_seq=vdom_seq,
                                start=start,
                                end=end,
                                pattern_name=name,
                                chain_type=pattern_set.chain_type,
                            )
                        )

        return matches


# Singleton instance for convenience
_default_matcher: Optional[VDomainMatcher] = None


def get_matcher() -> VDomainMatcher:
    """Get the default VDomainMatcher instance."""
    global _default_matcher
    if _default_matcher is None:
        _default_matcher = VDomainMatcher()
    return _default_matcher


def match_vdomain(aa_sequence: str) -> Optional[VDomainMatch]:
    """Convenience function to match a V-domain in a sequence.

    Args:
        aa_sequence: Amino acid sequence to test

    Returns:
        VDomainMatch if found, None otherwise
    """
    return get_matcher().match(aa_sequence)
