"""Chain identification step - the core of the pipeline.

This module implements the chain identification logic that finds antibody
chains in Trinity contigs. It is the Python equivalent of idChains.pl.

PERL COMPATIBILITY NOTES:
- Perl loads .bls files (Heavy.bls, L_Kappa.bls, L_Lambda.bls) and only
  processes contigs that appear in those BLAST results. Since input is the
  BLSTfltd.Trinity.fasta (already BLAST-filtered), this is mostly redundant,
  but in --perl-compat mode we enforce the strict pre-filter.
- Perl uses the BLAST aligned AA sequence to find the correct reading frame
  for ORF detection (used for BlastContigs.table generation).
- Perl collects ALL V-domain matches across all 6 frames per contig.
  The Python default also does this (no break after first match).
- Perl writes BlastContigs.table with contig_id, expression, ORF_AA,
  frame_AA, frame_DNA for each BLAST-hit contig.
"""

from pathlib import Path
from typing import Optional, Union
import logging

from ..core.translation import SixFrameTranslation
from ..core.orf_finder import ORFFinder
from ..core.pattern_matching import VDomainMatcher
from ..core.signal_peptide import SignalPeptideDetector
from ..core.species_detection import SpeciesDetector
from ..io.fasta import read_fasta, FastaRecord
from ..io.rsem_parser import RSEMLoader, DEFAULT_EXPRESSION
from ..models.chain import (
    Chain,
    VDomain,
    SignalPeptide,
    ConstantDomain,
    ORF as ORFModel,
)


logger = logging.getLogger(__name__)

BLAST_FILES = ["Heavy.bls", "L_Kappa.bls", "L_Lambda.bls"]


def load_blast_alignments(work_dir: Path, perl_compat: bool = False) -> dict[str, str]:
    """Load BLAST hit alignments from .bls files.

    Parses Heavy.bls, L_Kappa.bls, L_Lambda.bls and builds a dict
    mapping contig_id -> aligned_AA_sequence (with dashes stripped).

    The original Perl filter `unless (/Light/ or /Heavy/)` predates the
    split of Light.bls into L_Kappa.bls and L_Lambda.bls. Since those
    filenames no longer contain "Light", the filter only retains Heavy
    chain alignments.

    Default mode: Load all lines from all .bls files.
    perl_compat mode: Reproduce the original Perl filter behavior.
    """
    alignments: dict[str, str] = {}
    for bls_file in BLAST_FILES:
        bls_path = work_dir / bls_file
        if not bls_path.exists():
            logger.warning(f"BLAST file not found: {bls_path}")
            continue
        with open(bls_path, "r") as f:
            for line in f:
                # Perl compat: original filter skips L_Kappa and L_Lambda lines
                if perl_compat:
                    if "Light" not in line and "Heavy" not in line:
                        continue
                fields = line.strip().split("\t")
                if len(fields) >= 3:
                    contig_id = fields[1]
                    aligned_aa = fields[2].replace("-", "")
                    alignments[contig_id] = aligned_aa
    logger.info(f"Loaded {len(alignments)} BLAST hit alignments")
    return alignments


class ChainIdentifier:
    """Identifies antibody chains in Trinity contigs.

    The main chain identification class that:
    1. Reads FASTA sequences
    2. Translates in 6 frames
    3. Matches V-domain patterns
    4. Finds signal peptides
    5. Extracts constant domains
    6. Detects species and isotype
    """

    def __init__(self, perl_compat: bool = False):
        self.perl_compat = perl_compat
        self.vdomain_matcher = VDomainMatcher()
        self.sp_detector = SignalPeptideDetector(perl_compat=perl_compat)
        self.species_detector = SpeciesDetector(perl_compat=perl_compat)

    def process_fasta(
        self,
        fasta_path: Union[str, Path],
        rsem_path: Optional[Union[str, Path]] = None,
        work_dir: Optional[Union[str, Path]] = None,
    ) -> list[Chain]:
        """Process a FASTA file and identify all chains.

        Args:
            fasta_path: Path to input FASTA file (Trinity output)
            rsem_path: Optional path to RSEM results file
            work_dir: Working directory containing .bls files (for BLAST
                      pre-filtering and BlastContigs.table generation)
        """
        fasta_path = Path(fasta_path)
        if work_dir is None:
            work_dir = fasta_path.parent
        else:
            work_dir = Path(work_dir)

        # Load expression data
        rsem_loader = RSEMLoader()
        if rsem_path:
            rsem_loader.load(rsem_path)
            logger.info(f"Loaded {len(rsem_loader)} expression values")

        # Load BLAST alignments for pre-filtering and BlastContigs.table
        blast_alignments = load_blast_alignments(work_dir, self.perl_compat)

        # Build BlastContigs.table and get the BLAST hit table data
        blast_hits_table: dict[str, str] = {}

        chains: list[Chain] = []
        match_index = 0

        for record in read_fasta(fasta_path):
            contig_id = record.id
            dna_seq = record.sequence

            # In perl_compat mode, only process contigs with BLAST hits
            if self.perl_compat and blast_alignments and contig_id not in blast_alignments:
                continue

            expression = rsem_loader.get_expression(contig_id, DEFAULT_EXPRESSION)

            # Build BlastContigs.table entry using BLAST alignment
            if contig_id in blast_alignments:
                blast_hit_seq = blast_alignments[contig_id]
                table_entry = self._build_blast_table_entry(
                    record, blast_hit_seq, expression
                )
                if table_entry:
                    blast_hits_table[contig_id] = table_entry

            # Find chains in all 6 frames (no break - matches Perl behavior)
            contig_chains = self.process_contig(
                record, rsem_loader, match_index
            )
            chains.extend(contig_chains)
            match_index += len(contig_chains)

        # Write BlastContigs.table
        if blast_hits_table:
            table_path = work_dir / "BlastContigs.table"
            with open(table_path, "w") as f:
                for contig_id in sorted(blast_hits_table.keys()):
                    f.write(f"{contig_id}\t{blast_hits_table[contig_id]}\n")
            logger.info(f"Wrote BlastContigs.table with {len(blast_hits_table)} entries")

        logger.info(f"Identified {len(chains)} chains from {fasta_path}")
        return chains

    def _build_blast_table_entry(
        self, record: FastaRecord, blast_hit_seq: str, expression: float
    ) -> Optional[str]:
        """Build a BlastContigs.table entry for a contig.

        Finds the reading frame where the BLAST aligned AA appears,
        then extracts the complete ORF at that position.

        Perl overwrites the table entry for each frame where the hit is
        found (no break/last), so the LAST matching frame wins.

        Returns tab-separated: expression, ORF_AA, frame_AA, frame_DNA
        """
        translator = SixFrameTranslation(record.sequence)
        result = None

        for frame in translator:
            hit_pos = frame.aa_seq.find(blast_hit_seq)
            if hit_pos != -1:
                orf_finder = ORFFinder(frame.aa_seq)
                orf = orf_finder.get_orf_at_position(hit_pos)
                orf_aa = orf.aa_seq if orf else ""
                result = f"{expression}\t{orf_aa}\t{frame.aa_seq}\t{frame.dna_seq}"

        return result

    def process_contig(
        self,
        record: FastaRecord,
        rsem_loader: RSEMLoader,
        start_index: int = 0,
    ) -> list[Chain]:
        """Process a single contig and find chains across all 6 frames.

        Unlike earlier Python version that broke after first match,
        this now matches Perl behavior: finds matches in ALL frames.
        """
        contig_id = record.id
        dna_seq = record.sequence

        expression = rsem_loader.get_expression(contig_id, DEFAULT_EXPRESSION)
        translator = SixFrameTranslation(dna_seq)

        chains: list[Chain] = []
        match_index = start_index

        for frame in translator:
            aa_seq = frame.aa_seq

            vdom_match = self.vdomain_matcher.match(aa_seq)
            if not vdom_match:
                continue

            match_index += 1

            orf_finder = ORFFinder(aa_seq)
            orf = orf_finder.get_orf_at_position(vdom_match.start)
            if not orf:
                continue

            orf_dna = frame.get_dna_for_aa_range(orf.start, orf.end)
            orf_model = ORFModel(
                aa_seq=orf.aa_seq,
                dna_seq=orf_dna,
                start_aa=orf.start,
                end_aa=orf.end,
            )

            vdom_dna = frame.get_dna_for_aa_range(
                vdom_match.start, vdom_match.end
            )
            vdom_model = VDomain(
                aa_seq=vdom_match.aa_seq,
                dna_seq=vdom_dna,
                start_aa=vdom_match.start,
                end_aa=vdom_match.end,
            )

            sp_model = None
            sp_result = self.sp_detector.detect(aa_seq, vdom_match.start)
            if sp_result:
                sp_dna = frame.get_dna_for_aa_range(
                    sp_result.start, sp_result.end
                )
                sp_model = SignalPeptide(
                    aa_seq=sp_result.aa_seq,
                    dna_seq=sp_dna,
                    start_aa=sp_result.start,
                    end_aa=sp_result.end,
                )

            cd_model = None
            cd_start = vdom_match.end
            if cd_start < len(aa_seq):
                cd_end = aa_seq.find("*", cd_start)
                if cd_end == -1:
                    cd_end = len(aa_seq)
                if cd_end > cd_start:
                    cd_aa = aa_seq[cd_start:cd_end]
                    cd_dna = frame.get_dna_for_aa_range(cd_start, cd_end)
                    cd_model = ConstantDomain(
                        aa_seq=cd_aa,
                        dna_seq=cd_dna,
                        start_aa=cd_start,
                        end_aa=cd_end,
                    )

            cd_for_detection = cd_model.aa_seq if cd_model else ""
            detection = self.species_detector.detect(
                cd_for_detection, vdom_match.pattern_name
            )

            chain = Chain(
                contig_id=contig_id,
                match_index=match_index,
                match_type=vdom_match.pattern_name,
                expression=expression,
                frame=frame.frame,
                strand=frame.strand,
                v_domain=vdom_model,
                orf=orf_model,
                signal_peptide=sp_model,
                constant_domain=cd_model,
                species=detection.species,
                isotype=detection.isotype,
            )

            chains.append(chain)
            # No break - Perl processes all 6 frames and collects all matches

        return chains


def identify_chains(
    fasta_path: Union[str, Path],
    rsem_path: Optional[Union[str, Path]] = None,
    work_dir: Optional[Union[str, Path]] = None,
    perl_compat: bool = False,
) -> list[Chain]:
    """Convenience function to identify chains in a FASTA file."""
    identifier = ChainIdentifier(perl_compat=perl_compat)
    return identifier.process_fasta(fasta_path, rsem_path, work_dir)
