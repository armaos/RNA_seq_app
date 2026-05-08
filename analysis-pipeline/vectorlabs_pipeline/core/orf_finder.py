"""Open Reading Frame (ORF) detection in translated sequences.

Finds complete ORFs containing a given position by locating stop codons
and extracting the sequence between them.
"""

from dataclasses import dataclass
from typing import Optional


STOP_CODON = "*"


@dataclass
class ORF:
    """An identified Open Reading Frame."""

    aa_seq: str
    start: int  # 0-based start position (inclusive)
    end: int  # 0-based end position (exclusive)

    @property
    def length(self) -> int:
        """Length of ORF in amino acids."""
        return self.end - self.start


class ORFFinder:
    """Find ORFs in translated amino acid sequences.

    ORFs are bounded by stop codons (*) or sequence boundaries.
    Given a position of interest (e.g., V-domain match location),
    returns the complete ORF containing that position.

    Usage:
        >>> finder = ORFFinder("MKLV*ABCDEFG*XYZ")
        >>> orf = finder.get_orf_at_position(7)  # Position in "ABCDEFG"
        >>> print(orf.aa_seq)  # "ABCDEFG"
    """

    def __init__(self, aa_sequence: str):
        """Initialize with an amino acid sequence.

        Args:
            aa_sequence: Translated amino acid sequence (may contain * for stops)
        """
        self.aa_seq = aa_sequence
        self._stop_positions = self._find_stop_codons()

    def _find_stop_codons(self) -> list[int]:
        """Find all stop codon positions in the sequence.

        Returns:
            List of 0-based positions where stop codons occur
        """
        positions = []
        for i, aa in enumerate(self.aa_seq):
            if aa == STOP_CODON:
                positions.append(i)
        return positions

    def get_orf_at_position(self, position: int) -> Optional[ORF]:
        """Get the complete ORF containing the given position.

        Finds the ORF bounded by stop codons (or sequence ends) that
        contains the specified position.

        Args:
            position: 0-based position in the amino acid sequence

        Returns:
            ORF object with sequence and boundaries, or None if position
            is on a stop codon or out of bounds

        Raises:
            ValueError: If position is out of bounds
        """
        seq_length = len(self.aa_seq)

        # Bounds check
        if position < 0 or position >= seq_length:
            raise ValueError(
                f"Position {position} out of bounds for sequence length {seq_length}"
            )

        # Check if position is on a stop codon
        if self.aa_seq[position] == STOP_CODON:
            return None

        # Find ORF boundaries
        orf_start, orf_end = self._find_orf_boundaries(position)

        # Extract sequence
        orf_seq = self.aa_seq[orf_start:orf_end]

        return ORF(aa_seq=orf_seq, start=orf_start, end=orf_end)

    def _find_orf_boundaries(self, position: int) -> tuple[int, int]:
        """Find the start and end positions of the ORF containing position.

        Args:
            position: 0-based position within an ORF

        Returns:
            Tuple of (start, end) positions (start inclusive, end exclusive)
        """
        seq_length = len(self.aa_seq)

        if not self._stop_positions:
            # No stop codons - entire sequence is one ORF
            return 0, seq_length

        # Find which ORF this position falls in
        # ORFs are: [0, stop1), [stop1+1, stop2), [stop2+1, stop3), ...
        orf_start = 0
        orf_end = seq_length

        for i, stop_pos in enumerate(self._stop_positions):
            if stop_pos > position:
                # This stop codon comes after our position - it's our ORF end
                orf_end = stop_pos
                break
            else:
                # This stop codon comes before our position - ORF starts after it
                orf_start = stop_pos + 1

        # Handle edge case: position is after all stop codons
        if self._stop_positions and position > self._stop_positions[-1]:
            orf_start = self._stop_positions[-1] + 1
            orf_end = seq_length

        return orf_start, orf_end

    def get_all_orfs(self, min_length: int = 1) -> list[ORF]:
        """Get all ORFs in the sequence.

        Args:
            min_length: Minimum ORF length in amino acids (default 1)

        Returns:
            List of all ORFs meeting the minimum length requirement
        """
        orfs = []
        seq_length = len(self.aa_seq)

        if not self._stop_positions:
            # No stop codons - entire sequence is one ORF
            if seq_length >= min_length:
                orfs.append(ORF(aa_seq=self.aa_seq, start=0, end=seq_length))
            return orfs

        # First ORF: from start to first stop codon
        if self._stop_positions[0] > 0:
            start, end = 0, self._stop_positions[0]
            if end - start >= min_length:
                orfs.append(ORF(aa_seq=self.aa_seq[start:end], start=start, end=end))

        # Middle ORFs: between consecutive stop codons
        for i in range(len(self._stop_positions) - 1):
            start = self._stop_positions[i] + 1
            end = self._stop_positions[i + 1]
            if end - start >= min_length:
                orfs.append(ORF(aa_seq=self.aa_seq[start:end], start=start, end=end))

        # Last ORF: from last stop codon to end
        if self._stop_positions[-1] < seq_length - 1:
            start = self._stop_positions[-1] + 1
            end = seq_length
            if end - start >= min_length:
                orfs.append(ORF(aa_seq=self.aa_seq[start:end], start=start, end=end))

        return orfs

    @property
    def stop_positions(self) -> list[int]:
        """Get list of stop codon positions (read-only)."""
        return self._stop_positions.copy()
