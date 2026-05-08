"""RSEM results file parsing.

RSEM (RNA-Seq by Expectation Maximization) produces expression
quantification files. This module parses those files to extract
expression values for each contig/gene.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union


# Column indices in RSEM output
CONTIG_ID_COL = 0  # First column: gene/transcript ID
EXPRESSION_COL = 5  # Sixth column: TPM or similar expression value

# Default expression value when not found
DEFAULT_EXPRESSION = -1.0


@dataclass
class RSEMResult:
    """Expression result for a single contig/gene."""

    contig_id: str
    expression: float


def parse_rsem_file(
    path: Union[str, Path], expression_col: int = EXPRESSION_COL
) -> dict[str, float]:
    """Parse RSEM results file and return expression values.

    RSEM output format (tab-separated):
    gene_id  transcript_id(s)  length  effective_length  expected_count  TPM  FPKM

    We extract column 0 (gene_id) and column 5 (TPM) by default.

    Args:
        path: Path to RSEM results file
        expression_col: Column index for expression value (default 5)

    Returns:
        Dictionary mapping contig/gene IDs to expression values
    """
    path = Path(path)
    expression = {}

    with open(path, "r") as fh:
        # Skip header line
        _ = fh.readline()

        for line in fh:
            line = line.strip()

            # Skip empty lines and comments
            if not line or line.startswith("#"):
                continue

            fields = line.split("\t")

            # Skip malformed lines (need at least expression_col + 1 fields)
            if len(fields) <= expression_col:
                continue

            contig_id = fields[CONTIG_ID_COL]

            try:
                expr_value = float(fields[expression_col])
            except ValueError:
                continue

            # Warn about duplicates (shouldn't happen)
            if contig_id in expression:
                import warnings

                warnings.warn(
                    f"Duplicate contig ID in RSEM file: {contig_id}"
                )

            expression[contig_id] = expr_value

    return expression


def get_expression(
    expression_dict: dict[str, float],
    contig_id: str,
    default: float = DEFAULT_EXPRESSION,
) -> float:
    """Get expression value for a contig, with fallback.

    Args:
        expression_dict: Dictionary from parse_rsem_file
        contig_id: Contig/gene ID to look up
        default: Default value if not found

    Returns:
        Expression value or default
    """
    return expression_dict.get(contig_id, default)


class RSEMLoader:
    """Loader for RSEM expression data.

    Loads expression data once and provides lookup by contig ID.

    Usage:
        >>> loader = RSEMLoader("sample_rsem.genes.results.txt")
        >>> expr = loader.get_expression("TRINITY_DN1_c0_g1_i1")
    """

    def __init__(
        self,
        path: Optional[Union[str, Path]] = None,
        expression_col: int = EXPRESSION_COL,
    ):
        """Initialize loader.

        Args:
            path: Path to RSEM file (or None for empty loader)
            expression_col: Column index for expression value
        """
        self._expression: dict[str, float] = {}
        self._expression_col = expression_col

        if path:
            self.load(path)

    def load(self, path: Union[str, Path]) -> int:
        """Load expression data from file.

        Args:
            path: Path to RSEM results file

        Returns:
            Number of entries loaded
        """
        self._expression = parse_rsem_file(path, self._expression_col)
        return len(self._expression)

    def get_expression(
        self, contig_id: str, default: float = DEFAULT_EXPRESSION
    ) -> float:
        """Get expression value for a contig.

        Args:
            contig_id: Contig/gene ID
            default: Default value if not found

        Returns:
            Expression value
        """
        return get_expression(self._expression, contig_id, default)

    def __len__(self) -> int:
        """Return number of loaded expression values."""
        return len(self._expression)

    def __contains__(self, contig_id: str) -> bool:
        """Check if contig ID has expression data."""
        return contig_id in self._expression
