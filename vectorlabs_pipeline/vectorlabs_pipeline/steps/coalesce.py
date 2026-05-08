"""Cross-iteration result merging.

Replaces Perl coalesceResults.pl. Scans a results directory for
*_Chains.Summary.txt_N files, parses the chain and BLAST sections,
re-aggregates chains across all iterations, and produces a final
UltimateSummary.txt.

PERL COMPAT NOTE:
The original Perl coalesceResults.pl reads the first summary file for
every iteration instead of each file in turn. In --perl-compat mode
we reproduce this behavior. In default mode we read each file correctly.
"""

import logging
import re
import sys
from pathlib import Path
from typing import Optional, Union

from ..io.output_writer import OUTPUT_HEADERS

logger = logging.getLogger(__name__)


def _format_expression(expression: float) -> str:
    """Format expression value like Perl's sprintf("%-7.2f")."""
    if expression < 0:
        return "-1"
    return f"{expression:<7.2f}"


def coalesce_results(
    directory: Union[str, Path],
    output: Optional[Union[str, Path]] = None,
    perl_compat: bool = False,
) -> Path:
    """Coalesce iteration results into a single summary.

    Args:
        directory: Directory containing *_Chains.Summary.txt_N files
        output: Output file path (default: directory/UltimateSummary.txt)
        perl_compat: Match original Perl behavior (always read first file)

    Returns:
        Path to the output file
    """
    results_dir = Path(directory).resolve()

    # Find all summary iteration files
    summary_files = sorted(
        f for f in results_dir.iterdir()
        if re.search(r"Chains\.Summary\.txt_\d+$", f.name)
    )

    if not summary_files:
        raise FileNotFoundError(
            f"No Chains.Summary files found in {results_dir}"
        )

    logger.info(f"Found {len(summary_files)} summary files to coalesce")

    # Collect chains and BLAST hits from all files
    header = ""
    sample_name = ""
    all_chain_rows: list[dict] = []
    all_blast_lines: list[list[str]] = []

    for idx, summary_file in enumerate(summary_files):
        # Perl compat: original Perl always reads first file
        if perl_compat:
            file_to_read = summary_files[0]
        else:
            file_to_read = summary_file

        file_header, chains, blasts, file_sample = _parse_summary_file(
            file_to_read
        )

        if not header and file_header:
            header = file_header
        if not sample_name and file_sample:
            sample_name = file_sample

        all_chain_rows.extend(chains)
        all_blast_lines.extend(blasts)

    logger.info(
        f"Collected {len(all_chain_rows)} chains, "
        f"{len(all_blast_lines)} BLAST hits"
    )

    # Aggregate chains by V-domain AA sequence
    combined = _aggregate_chains(all_chain_rows, sample_name)

    # Sort: expression descending, chain type ascending, match type ascending
    sorted_chains = sorted(
        combined,
        key=lambda r: (
            -float(r["expression"]),
            r["chain_type"],
            r["match_type"],
        ),
    )

    # Re-number chain types (Heavy_1, Heavy_2, Light_1, etc.)
    sorted_chains = _renumber_chains(sorted_chains)

    # Deduplicate BLAST hits by contig ID, keeping highest expression
    blast_by_contig: dict[str, list[str]] = {}
    for hit in all_blast_lines:
        contig_id = hit[0] if hit else ""
        expr = float(hit[1]) if len(hit) > 1 else 0.0
        if contig_id not in blast_by_contig or expr > float(blast_by_contig[contig_id][1]):
            blast_by_contig[contig_id] = hit
    all_blast_lines = list(blast_by_contig.values())

    # Sort BLAST hits by expression (col 1) descending
    all_blast_lines.sort(key=lambda row: -float(row[1]) if len(row) > 1 else 0)

    # Write output
    if output is None:
        output = results_dir / "UltimateSummary.txt"
    output_path = Path(output)

    _write_output(output_path, header, sorted_chains, all_blast_lines)

    logger.info(
        f"Coalesced {len(sorted_chains)} unique chains to {output_path}"
    )
    return output_path


def _parse_summary_file(
    filepath: Path,
) -> tuple[str, list[dict], list[list[str]], str]:
    """Parse a Chains.Summary.txt file into header, chains, and BLAST hits.

    The file has three sections:
    1. Header line (starts with #)
    2. Chain data rows (tab-separated)
    3. BLAST hits (after first blank line, separated by many blank lines)

    Returns:
        (header, chain_rows, blast_lines, sample_name)
    """
    header = ""
    chain_rows: list[dict] = []
    blast_lines: list[list[str]] = []
    sample_name = ""
    blast_section = False

    with open(filepath, "r") as f:
        for line in f:
            line = line.rstrip("\n\r")

            # First blank line marks transition to BLAST section
            if not blast_section and line == "":
                blast_section = True
                continue

            # Skip blank lines
            if line == "":
                continue

            # Capture header (first comment line)
            if not header and line.startswith("#"):
                header = line
                continue

            # Skip other comments and debug lines
            if line.startswith("#") or line.startswith("D"):
                continue

            if not blast_section:
                # Chain section
                fields = line.split("\t")
                if len(fields) < 18:
                    continue

                if not sample_name:
                    sample_name = fields[0]

                chain_rows.append({
                    "sample_name": fields[0],
                    "chain_type": fields[1],
                    "match_type": fields[2],
                    "expression": fields[3],
                    "v_domain_seq": fields[4],
                    "species": fields[5],
                    "isotype": fields[6],
                    "frame_strand": fields[7],
                    "sp_start": fields[8],
                    "v_start": fields[9],
                    "v_end": fields[10],
                    "sp_aa": fields[11],
                    "cd_aa": fields[12],
                    "sp_dna": fields[13],
                    "v_dna": fields[14],
                    "cd_dna": fields[15],
                    "orf_aa": fields[16],
                    "orf_dna": fields[17],
                })
            else:
                # BLAST section
                fields = line.split("\t")
                if fields:
                    blast_lines.append(fields)

    return header, chain_rows, blast_lines, sample_name


def _aggregate_chains(
    chain_rows: list[dict], sample_name: str
) -> list[dict]:
    """Aggregate chains by V-domain AA sequence.

    Groups by V-domain, sums expression, keeps representative with
    longest constant domain (matching Perl logic).
    """
    groups: dict[str, dict] = {}

    for row in chain_rows:
        vdom_key = row["v_domain_seq"]

        if vdom_key not in groups:
            groups[vdom_key] = {
                "total_expression": 0.0,
                "best": row,
                "best_cd_len": len(row.get("cd_aa", "")),
            }

        groups[vdom_key]["total_expression"] += float(row["expression"])

        # Update representative if this has a longer constant domain
        cd_len = len(row.get("cd_aa", ""))
        if cd_len > groups[vdom_key]["best_cd_len"]:
            groups[vdom_key]["best"] = row
            groups[vdom_key]["best_cd_len"] = cd_len

    # Build output rows
    result = []
    for vdom_key, group in groups.items():
        best = group["best"]

        # Determine chain tag (Heavy/Light) from match type
        match_type = best["match_type"]
        if "Kap" in match_type or "Lmb" in match_type:
            chain_tag = "Light"
        else:
            chain_tag = "Heavy"

        result.append({
            "sample_name": sample_name or best["sample_name"],
            "chain_type": chain_tag + "_0",  # Placeholder, re-numbered later
            "match_type": match_type,
            "expression": _format_expression(group['total_expression']),
            "v_domain_seq": vdom_key,
            "species": best["species"],
            "isotype": best["isotype"],
            "frame_strand": best["frame_strand"],
            "sp_start": best["sp_start"],
            "v_start": best["v_start"],
            "v_end": best["v_end"],
            "sp_aa": best["sp_aa"],
            "cd_aa": best["cd_aa"],
            "sp_dna": best["sp_dna"],
            "v_dna": best["v_dna"],
            "cd_dna": best["cd_dna"],
            "orf_aa": best["orf_aa"],
            "orf_dna": best["orf_dna"],
        })

    return result


def _renumber_chains(rows: list[dict]) -> list[dict]:
    """Re-number chain types after sorting (Heavy_1, Heavy_2, Light_1, ...)."""
    counters: dict[str, int] = {}
    for row in rows:
        # Extract base chain type (Heavy or Light)
        match = re.match(r"^(\w+?)_", row["chain_type"])
        chain_base = match.group(1) if match else row["chain_type"]
        counters[chain_base] = counters.get(chain_base, 0) + 1
        row["chain_type"] = f"{chain_base}_{counters[chain_base]}"
    return rows


def _write_output(
    output_path: Path,
    header: str,
    sorted_chains: list[dict],
    blast_lines: list[list[str]],
) -> None:
    """Write the coalesced output file."""
    with open(output_path, "w") as f:
        # Header
        if header:
            f.write(header + "\n")
        else:
            f.write("#" + "\t".join(OUTPUT_HEADERS) + "\n")

        # Chain rows
        for row in sorted_chains:
            line = "\t".join([
                row["sample_name"], row["chain_type"], row["match_type"],
                row["expression"], row["v_domain_seq"], row["species"],
                row["isotype"], row["frame_strand"], row["sp_start"],
                row["v_start"], row["v_end"], row["sp_aa"], row["cd_aa"],
                row["sp_dna"], row["v_dna"], row["cd_dna"],
                row["orf_aa"], row["orf_dna"],
            ])
            f.write(line + "\n")

        # Pad to row 5000
        padding = 5000 - len(sorted_chains) - 2
        if padding > 0:
            f.write("\n" * padding)

        # BLAST hits
        for hit in blast_lines:
            f.write("\t".join(hit) + "\n")
