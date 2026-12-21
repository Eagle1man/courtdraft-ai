"""Deterministic and model-assisted capability wrappers.

Capabilities are thin wrappers over existing services: they do not duplicate
extraction/verification logic. Each wrapper returns a CapabilityResult with
explicit status, evidence refs and uncertainties.
"""

from __future__ import annotations

from app.harnesses.capabilities.c01_inventory import C01InventoryCapability
from app.harnesses.capabilities.c02_retrieval import C02RetrievalCapability
from app.harnesses.capabilities.c03_fact_extraction import C03FactExtractionCapability
from app.harnesses.capabilities.c04_entity_resolution import C04EntityResolutionCapability
from app.harnesses.capabilities.c05_chronology import C05ChronologyCapability
from app.harnesses.capabilities.c06_contradiction import C06ContradictionCapability
from app.harnesses.capabilities.c07_money_ledger import C07MoneyLedgerCapability
from app.harnesses.capabilities.c08_local_law_snapshot import C08LocalLawSnapshotCapability
from app.harnesses.capabilities.c09_evidence_sufficiency import C09EvidenceSufficiencyCapability
from app.harnesses.capabilities.c10_section_composition import C10SectionCompositionCapability
from app.harnesses.capabilities.c11_final_audit import C11FinalAuditCapability
from app.harnesses.capabilities.c12_court_practice import C12CourtPracticeCapability

__all__ = [
    "C01InventoryCapability",
    "C02RetrievalCapability",
    "C03FactExtractionCapability",
    "C04EntityResolutionCapability",
    "C05ChronologyCapability",
    "C06ContradictionCapability",
    "C07MoneyLedgerCapability",
    "C08LocalLawSnapshotCapability",
    "C09EvidenceSufficiencyCapability",
    "C10SectionCompositionCapability",
    "C11FinalAuditCapability",
    "C12CourtPracticeCapability",
]

PHASE2_CAPABILITIES = (
    C01InventoryCapability(),
    C02RetrievalCapability(),
    C03FactExtractionCapability(),
    C07MoneyLedgerCapability(),
    C08LocalLawSnapshotCapability(),
    C11FinalAuditCapability(),
)

ALL_CAPABILITIES = (
    C01InventoryCapability(),
    C02RetrievalCapability(),
    C03FactExtractionCapability(),
    C04EntityResolutionCapability(),
    C05ChronologyCapability(),
    C06ContradictionCapability(),
    C07MoneyLedgerCapability(),
    C08LocalLawSnapshotCapability(),
    C09EvidenceSufficiencyCapability(),
    C10SectionCompositionCapability(),
    C11FinalAuditCapability(),
    C12CourtPracticeCapability(),
)
