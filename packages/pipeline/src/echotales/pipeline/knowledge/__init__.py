"""Per-novel knowledge base: time-indexed character dossiers, a learned world glossary, future-aware chapter briefs.

The storyboard director reads these so a chapter is adapted with knowledge of the whole volume (what a person looks
like at a story time, what a title means in this book, who in chapter N matters later). Nothing here is a rule table:
every fact carries a verbatim quote and block, and every term is learned from the novel's own text.
"""

from echotales.pipeline.knowledge.affiliation_extract import (
    LookCheckpoint,
    character_checkpoints,
    expand_group_cast,
    extract_volume_affiliations,
)
from echotales.pipeline.knowledge.claims import (
    ClaimsExtractReport,
    answer_probe_e3,
    extract_claims_for_novel,
    format_epistemic_context,
)
from echotales.pipeline.knowledge.dossier import Dossier, DossierFact, build_dossiers, dossier_at
from echotales.pipeline.knowledge.future_brief import build_brief, build_briefs
from echotales.pipeline.knowledge.glossary import build_glossary, load_glossary
from echotales.pipeline.knowledge.location_extract import (
    LocationExtractReport,
    extract_volume_locations,
)

__all__ = [
    "ClaimsExtractReport",
    "Dossier",
    "DossierFact",
    "LocationExtractReport",
    "LookCheckpoint",
    "answer_probe_e3",
    "build_brief",
    "build_briefs",
    "build_dossiers",
    "build_glossary",
    "character_checkpoints",
    "dossier_at",
    "expand_group_cast",
    "extract_claims_for_novel",
    "extract_volume_affiliations",
    "extract_volume_locations",
    "format_epistemic_context",
    "load_glossary",
]
