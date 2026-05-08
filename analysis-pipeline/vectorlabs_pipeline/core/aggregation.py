"""Chain aggregation and grouping for summarization.

Groups chains by V-domain sequence and aggregates expression values.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from ..models.chain import Chain, ChainType


@dataclass
class AggregatedChain:
    """An aggregated chain group with summed expression.

    Represents multiple chains with identical V-domain sequences,
    with expression values summed and the best representative selected.
    """

    v_domain_seq: str
    total_expression: float
    representative: Chain  # Chain with longest constant domain
    chain_count: int  # Number of chains in this group

    @property
    def chain_type(self) -> ChainType:
        """Get chain type from representative."""
        return self.representative.chain_type

    @property
    def chain_tag(self) -> str:
        """Get human-readable chain tag (Heavy/Light)."""
        ct = self.chain_type
        if ct == ChainType.HEAVY:
            return "Heavy"
        elif ct in (ChainType.KAPPA, ChainType.LAMBDA):
            return "Light"
        return "Unknown"


class ChainAggregator:
    """Aggregates chains by V-domain sequence.

    Groups chains with identical V-domain sequences:
    - Sums expression values
    - Selects representative with longest constant domain
    - Sorts by chain type, expression, match type

    Usage:
        >>> aggregator = ChainAggregator()
        >>> aggregated = aggregator.aggregate(chains)
        >>> sorted_chains = aggregator.sort(aggregated)
    """

    def aggregate(self, chains: list[Chain]) -> list[AggregatedChain]:
        """Aggregate chains by V-domain sequence.

        Args:
            chains: List of Chain objects

        Returns:
            List of AggregatedChain objects
        """
        # Group by V-domain sequence
        groups: dict[str, list[Chain]] = defaultdict(list)
        for chain in chains:
            groups[chain.v_domain.aa_seq].append(chain)

        # Create aggregated chains
        aggregated = []
        for vdom_seq, group_chains in groups.items():
            # Sum expression
            total_exp = sum(
                c.expression for c in group_chains if c.expression >= 0
            )

            # Find representative (longest constant domain)
            representative = self._select_representative(group_chains)

            aggregated.append(
                AggregatedChain(
                    v_domain_seq=vdom_seq,
                    total_expression=total_exp,
                    representative=representative,
                    chain_count=len(group_chains),
                )
            )

        return aggregated

    def _select_representative(self, chains: list[Chain]) -> Chain:
        """Select representative chain (longest constant domain).

        Uses >= comparison so the LAST chain with equal CD length wins,
        matching Perl's iteration behavior.

        Args:
            chains: List of chains in group

        Returns:
            Chain with longest constant domain (last wins on tie)
        """

        def cd_length(chain: Chain) -> int:
            if chain.constant_domain:
                return len(chain.constant_domain.aa_seq)
            return 0

        best = chains[0]
        for chain in chains[1:]:
            if cd_length(chain) >= cd_length(best):
                best = chain
        return best

    def sort(
        self, aggregated: list[AggregatedChain]
    ) -> list[AggregatedChain]:
        """Sort aggregated chains by type, expression, match type.

        Sort order:
        1. Chain type (Heavy before Light)
        2. Expression (descending)
        3. Match type (alphabetical)

        Args:
            aggregated: List of AggregatedChain objects

        Returns:
            Sorted list
        """
        return sorted(
            aggregated,
            key=lambda a: (
                a.chain_tag,  # Heavy < Light alphabetically
                -a.total_expression,  # Descending
                a.representative.match_type,
            ),
        )

    def aggregate_and_sort(self, chains: list[Chain]) -> list[AggregatedChain]:
        """Aggregate chains and sort results.

        Convenience method combining aggregate() and sort().

        Args:
            chains: List of Chain objects

        Returns:
            Sorted list of AggregatedChain objects
        """
        aggregated = self.aggregate(chains)
        return self.sort(aggregated)


def aggregate_chains(chains: list[Chain]) -> list[AggregatedChain]:
    """Convenience function to aggregate and sort chains.

    Args:
        chains: List of Chain objects

    Returns:
        Sorted list of AggregatedChain objects
    """
    aggregator = ChainAggregator()
    return aggregator.aggregate_and_sort(chains)
