"""Species and isotype peptide signatures for antibody detection.

These peptides are found in the constant domain and used to identify
the species (Mouse, Rat, Human, etc.) and isotype (IgG1, IgA, kappa, etc.)
of antibody chains.

Primary peptides are longer and more specific; secondary peptides are
shorter fallback patterns used when primary patterns don't match.
"""

from dataclasses import dataclass
from typing import Dict


@dataclass
class PeptideSignature:
    """A peptide signature for species/isotype detection."""

    peptide: str  # Amino acid sequence
    isotype: str  # e.g., "IgG1", "IgM", "kappa", "lambda"
    species: str  # e.g., "Mouse", "Rat", "Human"


# Primary peptide signatures (longer, more specific)
# Format: {isotype: {peptide: species}}
PRIMARY_PEPTIDES: Dict[str, Dict[str, str]] = {
    # Heavy chain (IgG, IgM, IgA, IgE)
    "IgG1": {
        "VPRDCGCKPCIC": "Mouse",
        "EPKSCDKTHTCPPCP": "Human",
    },
    "IgG2a": {
        "EPRGPTIKPCPPC": "Mouse",
        "VPRECNPCGCT": "Rat",
    },
    "IgG2a(b)": {
        "EPRVPITQNPCPPH": "Mouse",
    },
    "IgG2b": {
        "EPSGPISTINPCPPC": "Mouse",
        "ERRNGGIGHKCPTCPTC": "Rat",
    },
    "IgG2c": {
        "EPRVPITQNPCPPL": "Mouse",
        "ESRRPIPPNSCPPC": "Mouse",
        "EPRRPKPRPPTDICSC": "Rat",
    },
    "IgG3": {
        "EPRIPKPSTPPGSS": "Mouse",
        "ELKTPLGDTTHTCPRCPEP": "Human",
    },
    "IgG2": {
        "ERKCCVECPPCP": "Human",
    },
    "IgG4": {
        "ESKYGPPCPSCP": "Human",
    },
    "IgG": {
        "VPGDGSGCKPCTCP": "Hamster",
        "DTCPNPPDPCPTCP": "Hamster",
        "KVDKTVAPSTCSKP": "Rabbit",
    },
    "IgM": {
        "RDGFSGPAPRKSKLICEAT": "Mouse",
        "RDAFSGPAPRKSRLICEAT": "Rat",
        "VIAELPPKVSVFVPPRDGFFGN": "Human",
    },
    "IgA": {
        "GPTPPPPITIP": "Mouse",
        "GICSPPTTPPP": "Mouse",
        "GPPPPCPPCP": "Mouse",
        "GPPPPCPPLP": "Mouse",
        "SVECPGPKPSL": "Rat",
    },
    "IgA1": {
        "PSTPPTPSPSTPPTPSPS": "Human",
    },
    "IgA2": {
        "VPPPPPCCH": "Human",
    },
    "IgE": {
        "PSFNESRTILVRPVNIT": "Mouse",
        "LTIRARPVNITKPTVDL": "Rat",
        "VCSRDFTPPTVKILQSSCDGG": "Human",
    },
    # Light chain (kappa, lambda)
    "kappa": {
        "ADAAPTVSIFPPSSE": "Mouse",
        "ADAAPTVSIFPPSTE": "Rat",
        "ADAAPTVSIFPPSME": "Rat",
        "ADAKPTVSIFPPSSE": "Hamster",
        "DPVAPTVLIFPPAAD": "Rabbit",
        "ATLAPTVLIFPPSPA": "Rabbit",
        "PPIAPTVLLFPPSAD": "Rabbit",
        "DPVAPTVLIFPPSPA": "Rabbit",
        "DPVAPSVLLFPPSKE": "Rabbit",
        "TVAAPSVFIFPPSDE": "Human",
    },
    "lambda": {
        "QPKSSPSVTLFPPSS": "Mouse",
        "QPKSTPTLTVFPPSS": "Mouse",
        "QPKSTPTLTMFPPSP": "Mouse",
        "QPKATPSVNLFPPSS": "Mouse",
        "QPKATPSVTLFPPSS": "Rat",
        "QPKSTPTLTVFPPST": "Rat",
        "QPNAAPSVTLFPPSS": "Hamster",
        "GQPVVAPLVTLFPPS": "Rabbit",
        "GQPVVAPLVILFPPS": "Rabbit",
        "PKANPTVTLFPPSSE": "Human",
        "PKAAPSVTLFPPSSE": "Human",
    },
}

# Secondary peptide signatures (shorter, fallback patterns)
SECONDARY_PEPTIDES: Dict[str, Dict[str, str]] = {
    # Heavy chain
    "IgG": {
        "AKTTPPS": "Mouse",
        "ASTTPPK": "Goat",
        "GQPKAPS": "Rabbit",
        "ASTKGPS": "Human",
    },
    "IgG1": {
        "AETTAPS": "Rat",
    },
    "IgG2c": {
        "AKTTAPS": "Mouse",
        "AQTTAPS": "Rat",
        "ARTTAPS": "Rat",
    },
    "IgG3": {
        "ATTTAPS": "Mouse",
    },
    "IgM": {
        "ESQSFPN": "Mouse",
        "ESQSSPT": "Rat",
        "GSASAPT": "Human",
    },
    "IgA": {
        "ESARNPT": "Mouse",
        "EPAREPT": "Mouse",
        "EPARQPT": "Mouse",
        "ESAKDPT": "Rat",
        "ASPTSPK": "Human",
    },
    "IgE": {
        "ASIRNPQ": "Mouse",
        "VSVKAPS": "Rat",
        "ASTQSPS": "Human",
    },
    # Light chain
    "kappa": {
        "ADAAPTV": "Species_UNK",
        "ADAKPTV": "Hamster",
        "DPVAPTV": "Rabbit",
        "ATLAPTV": "Rabbit",
        "PPIAPTV": "Rabbit",
        "DPVAPSV": "Rabbit",
        "TVAAPSV": "Human",
        "SDAQPSV": "Goat",
    },
    "lambda": {
        "QPKSSPS": "Mouse",
        "QPKSTPT": "Species_UNK",
        "QPKATPS": "Species_UNK",
        "QPNAAPS": "Hamster",
        "GQPVVAP": "Rabbit",
        "PKANPTV": "Human",
        "PKAAPSV": "Human",
        "QPKSAPS": "Goat",
    },
}


def get_all_peptide_signatures(tier: str = "primary") -> list[PeptideSignature]:
    """Get all peptide signatures as a flat list.

    Args:
        tier: "primary" or "secondary"

    Returns:
        List of PeptideSignature objects
    """
    peptides = PRIMARY_PEPTIDES if tier == "primary" else SECONDARY_PEPTIDES
    signatures = []

    for isotype, peptide_dict in peptides.items():
        for peptide, species in peptide_dict.items():
            signatures.append(
                PeptideSignature(peptide=peptide, isotype=isotype, species=species)
            )

    return signatures


def get_peptides_for_chain_type(
    chain_type: str, tier: str = "primary"
) -> list[PeptideSignature]:
    """Get peptides for a specific chain type.

    Args:
        chain_type: "Heavy", "Lambda", or "Kappa"
        tier: "primary" or "secondary"

    Returns:
        List of PeptideSignature objects for the chain type
    """
    peptides = PRIMARY_PEPTIDES if tier == "primary" else SECONDARY_PEPTIDES

    # Convert chain type to tag
    chain_lower = chain_type.lower()
    if "kap" in chain_lower:
        tag = "kappa"
    elif "lmb" in chain_lower or "lambda" in chain_lower:
        tag = "lambda"
    elif "hv" in chain_lower or "heavy" in chain_lower:
        tag = "Ig"
    else:
        return []

    signatures = []
    for isotype, peptide_dict in peptides.items():
        # Filter by chain tag
        if tag in isotype.lower() or isotype.lower().startswith(tag.lower()):
            for peptide, species in peptide_dict.items():
                signatures.append(
                    PeptideSignature(peptide=peptide, isotype=isotype, species=species)
                )

    return signatures
