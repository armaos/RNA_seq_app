"""Species and isotype detection from constant domain sequences.

Searches for peptide signatures in the constant domain to identify
the species (Mouse, Rat, Human, etc.) and isotype (IgG1, kappa, etc.)
of antibody chains.

PERL COMPATIBILITY NOTES:
- In Perl's idChains.pl, detectSpeciesIsoType returns (IsoType, Species)
  but the caller assigns them as ($Species, $IsoType), effectively swapping
  the two values in intermediate output. However, summariseChains.pl
  re-swaps them when building the final output, so the final summary
  output is semantically correct. Since the double-swap cancels out,
  we produce correct values directly in both modes.
- Unknown values use Perl's format: "Species_UNK" / "IsoType_UNK".
"""

from dataclasses import dataclass
from typing import Optional

from ..patterns.species_peptides import (
    PRIMARY_PEPTIDES,
    SECONDARY_PEPTIDES,
)


MIN_SEQUENCE_LENGTH = 5


@dataclass
class SpeciesDetectionResult:
    species: str   # e.g., "Mouse", "Rat", "Human", "Species_UNK"
    isotype: str   # e.g., "IgG1", "IgM", "kappa", "lambda", "IsoType_UNK"


class SpeciesDetector:
    def __init__(self, primary_peptides=None, secondary_peptides=None,
                 perl_compat=False):
        self.primary_peptides = primary_peptides or PRIMARY_PEPTIDES
        self.secondary_peptides = secondary_peptides or SECONDARY_PEPTIDES
        self.perl_compat = perl_compat

    def detect(self, constant_domain: str, chain_type: str) -> SpeciesDetectionResult:
        result = self._detect_with_peptides(constant_domain, chain_type, self.primary_peptides)

        # In the original Perl, secondary detection never runs due to how
        # the return values are assigned at the call site.
        # perl_compat mode matches this by skipping secondary detection.
        if not self.perl_compat and (result.species == "Species_UNK" or result.isotype == "IsoType_UNK"):
            secondary = self._detect_with_peptides(constant_domain, chain_type, self.secondary_peptides)
            if secondary.species != "Species_UNK":
                result = SpeciesDetectionResult(
                    species=secondary.species,
                    isotype=secondary.isotype if secondary.isotype != "IsoType_UNK" else result.isotype,
                )
            elif secondary.isotype != "IsoType_UNK":
                result = SpeciesDetectionResult(
                    species=result.species,
                    isotype=secondary.isotype,
                )

        # NOTE: Perl has a double-swap bug (idChains swaps → summarise swaps back)
        # that cancels out, so the final output is correct. We just produce
        # correct values directly in both modes.
        return result

    def _detect_with_peptides(self, sequence, chain_type, peptides) -> SpeciesDetectionResult:
        if len(sequence) < MIN_SEQUENCE_LENGTH:
            return SpeciesDetectionResult(species="Species_UNK", isotype="IsoType_UNK")

        chain_tag = self._get_chain_tag(chain_type)
        detected_species = None
        detected_isotype = None

        for isotype, peptide_dict in peptides.items():
            if not self._isotype_matches_chain(isotype, chain_tag):
                continue
            for peptide, species in peptide_dict.items():
                if peptide in sequence:
                    if detected_isotype is not None and detected_isotype != isotype:
                        detected_isotype = "IsoType_Inconsistent"
                    else:
                        detected_isotype = isotype
                    if detected_species is not None and detected_species != species:
                        detected_species = "Species_Inconsistent"
                    else:
                        detected_species = species

        return SpeciesDetectionResult(
            species=detected_species or "Species_UNK",
            isotype=detected_isotype or "IsoType_UNK",
        )

    def _get_chain_tag(self, chain_type: str) -> str:
        chain_lower = chain_type.lower()
        # Handles both pattern names ("1_Hv_Complete", "3_Kap_Complete")
        # and chain type strings ("Heavy", "Kappa", "Lambda")
        if "kap" in chain_lower or "kappa" in chain_lower:
            return "kappa"
        elif "lmb" in chain_lower or "lambda" in chain_lower:
            return "lambda"
        elif "hv" in chain_lower or "heavy" in chain_lower:
            return "Ig"
        return ""

    def _isotype_matches_chain(self, isotype: str, chain_tag: str) -> bool:
        isotype_lower = isotype.lower()
        if chain_tag == "Ig":
            return isotype_lower.startswith("ig")
        elif chain_tag == "kappa":
            return isotype_lower == "kappa"
        elif chain_tag == "lambda":
            return isotype_lower == "lambda"
        return False


_default_detector: Optional[SpeciesDetector] = None


def get_detector(perl_compat: bool = False) -> SpeciesDetector:
    global _default_detector
    if _default_detector is None or _default_detector.perl_compat != perl_compat:
        _default_detector = SpeciesDetector(perl_compat=perl_compat)
    return _default_detector


def detect_species_isotype(constant_domain: str, chain_type: str,
                           perl_compat: bool = False) -> SpeciesDetectionResult:
    return get_detector(perl_compat).detect(constant_domain, chain_type)
