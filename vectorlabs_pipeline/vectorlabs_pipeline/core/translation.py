"""Six-frame translation for DNA sequences.

Translates DNA sequences in all 6 reading frames (3 forward + 3 reverse)
and provides coordinate mapping between amino acid and DNA positions.
"""

from dataclasses import dataclass
from typing import Iterator

from Bio.Seq import Seq


@dataclass
class TranslatedFrame:
    """A single translated reading frame."""

    aa_seq: str
    dna_seq: str
    frame: int  # 0, 1, or 2
    strand: str  # "F" or "R"

    def aa_to_dna_start(self, aa_pos: int) -> int:
        """Convert amino acid position to DNA start position.

        Args:
            aa_pos: 0-based amino acid position in this frame

        Returns:
            0-based DNA position where this codon starts
        """
        return 3 * aa_pos + self.frame

    def aa_to_dna_end(self, aa_pos: int) -> int:
        """Convert amino acid position to DNA end position (exclusive).

        Args:
            aa_pos: 0-based amino acid position in this frame

        Returns:
            0-based DNA position where this codon ends (exclusive)
        """
        return 3 * (aa_pos + 1) + self.frame

    def get_dna_for_aa_range(self, aa_start: int, aa_end: int) -> str:
        """Extract DNA sequence for an amino acid range.

        Args:
            aa_start: 0-based start position (inclusive)
            aa_end: 0-based end position (exclusive)

        Returns:
            DNA subsequence corresponding to the AA range
        """
        dna_start = self.aa_to_dna_start(aa_start)
        dna_length = 3 * (aa_end - aa_start)
        return self.dna_seq[dna_start : dna_start + dna_length]

    @property
    def frame_strand(self) -> str:
        """Return combined frame_strand identifier like '0_F' or '2_R'."""
        return f"{self.frame}_{self.strand}"


class SixFrameTranslation:
    """Translate DNA sequence in all 6 reading frames.

    The 6 frames are:
    - Forward strand: frames 0, 1, 2 (offsets from 5' end)
    - Reverse strand: frames 0, 1, 2 (offsets from 5' end of reverse complement)

    Usage:
        >>> translator = SixFrameTranslation("ATGCGATCGATCG")
        >>> for frame in translator:
        ...     print(f"{frame.strand}:{frame.frame} -> {frame.aa_seq}")
    """

    def __init__(self, dna_sequence: str):
        """Initialize with a DNA sequence.

        Args:
            dna_sequence: DNA sequence string (A, T, G, C)
        """
        self.original_dna = dna_sequence.upper()
        self._seq = Seq(self.original_dna)
        self._revcomp_seq = self._seq.reverse_complement()
        self._frames: list[TranslatedFrame] = []
        self._translate_all_frames()

    def _translate_all_frames(self) -> None:
        """Translate DNA in all 6 frames.

        Frame order is interleaved to match Perl's iteration order:
        (0,F), (0,R), (1,F), (1,R), (2,F), (2,R)
        """
        revcomp_dna = str(self._revcomp_seq)

        for frame in (0, 1, 2):
            # Forward frame
            frame_seq = self._seq[frame:]
            trim_len = len(frame_seq) - (len(frame_seq) % 3)
            aa_seq = str(frame_seq[:trim_len].translate())
            self._frames.append(
                TranslatedFrame(
                    aa_seq=aa_seq,
                    dna_seq=self.original_dna,
                    frame=frame,
                    strand="F",
                )
            )

            # Reverse frame (same offset on reverse complement)
            frame_seq = self._revcomp_seq[frame:]
            trim_len = len(frame_seq) - (len(frame_seq) % 3)
            aa_seq = str(frame_seq[:trim_len].translate())
            self._frames.append(
                TranslatedFrame(
                    aa_seq=aa_seq,
                    dna_seq=revcomp_dna,
                    frame=frame,
                    strand="R",
                )
            )

    def __iter__(self) -> Iterator[TranslatedFrame]:
        """Iterate over all 6 frames."""
        return iter(self._frames)

    def __len__(self) -> int:
        """Return number of frames (always 6)."""
        return len(self._frames)

    def get_frame(self, frame: int, strand: str) -> TranslatedFrame:
        """Get a specific frame by frame number and strand.

        Args:
            frame: Frame offset (0, 1, or 2)
            strand: "F" for forward, "R" for reverse

        Returns:
            The requested TranslatedFrame

        Raises:
            ValueError: If frame or strand is invalid
        """
        if frame not in (0, 1, 2):
            raise ValueError(f"Frame must be 0, 1, or 2, got {frame}")
        if strand not in ("F", "R"):
            raise ValueError(f"Strand must be 'F' or 'R', got {strand}")

        # Interleaved order: (0F,0R,1F,1R,2F,2R)
        index = frame * 2 if strand == "F" else frame * 2 + 1
        return self._frames[index]

    @property
    def forward_frames(self) -> list[TranslatedFrame]:
        """Return the 3 forward strand frames."""
        return [self._frames[i] for i in (0, 2, 4)]

    @property
    def reverse_frames(self) -> list[TranslatedFrame]:
        """Return the 3 reverse strand frames."""
        return [self._frames[i] for i in (1, 3, 5)]
