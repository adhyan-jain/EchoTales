"""Novel Identity & Evidence Benchmark: 10 genre-general adversarial test cases.

Each case constructs a compact, self-contained synthetic chapter sequence paired with:
  - exact character-offset `GoldSet` mentions (including `is_unresolved_gold`),
  - hard `NegativeIdentityPair` (`cannot_link`) expectations,
  - `AttributedClaimGold` knowledge / retraction / unknown-abstention expectations.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from echotales.core.enums import AliasType, BlockType
from echotales.core.models import Block, Chapter
from echotales.pipeline.eval.gold import (
    AttributedClaimGold,
    GoldMention,
    GoldSet,
    MentionCategory,
    MentionKind,
    NegativeIdentityPair,
    Provenance,
    ReviewDepth,
)

BENCHMARK_REVIEWER = "benchmark-curator"


@dataclass(slots=True)
class BenchmarkCase:
    """One adversarial identity & evidence benchmark scenario."""

    case_id: str
    title: str
    description: str
    novel_id: str
    chapters: list[Chapter]
    gold_mentions: GoldSet
    negative_pairs: list[NegativeIdentityPair] = field(default_factory=list)
    claim_probes: list[AttributedClaimGold] = field(default_factory=list)
    expectations: dict[str, object] = field(default_factory=dict)


def _gm(
    novel_id: str,
    chapter: float,
    text: str,
    surface: str,
    *,
    identity: str = "",
    kind: MentionKind = MentionKind.CHARACTER,
    alias_type: AliasType = AliasType.RIGID_NAME,
    category: MentionCategory = MentionCategory.PROPER,
    unresolved: bool = False,
    occurrence: int = 0,
) -> GoldMention:
    """Build a verified human-confirmed `GoldMention` anchored at the n-th occurrence."""
    idx = -1
    pos = 0
    for _ in range(occurrence + 1):
        idx = text.index(surface, pos)
        pos = idx + 1
    return GoldMention(
        novel_id=novel_id,
        chapter=chapter,
        offset=idx,
        surface=surface,
        identity=identity,
        kind=kind,
        alias_type=alias_type,
        provenance=Provenance.HUMAN,
        confirmed=True,
        confirmed_by=BENCHMARK_REVIEWER,
        review_depth=ReviewDepth.PER_RECORD,
        mention_category=category.value,
        is_unresolved_gold=unresolved,
    )


def _ch(novel_id: str, num: float, body: str) -> Chapter:
    return Chapter(
        novel_id=novel_id,
        number=num,
        title=f"Chapter {int(num)}",
        source_href=f"ch{int(num)}.html",
        blocks=[Block(index=0, block_type=BlockType.PROSE, text=body)],
    )


def case_01_shared_surname() -> BenchmarkCase:
    """Shared surname (`Arthur Vane` vs `First Elder / Lord Vane`) never merges."""
    nid = "bench-shared-surname"
    c1 = (
        "Arthur Vane stood at the gate of Vane Manor while First Elder Darius Vane "
        "presided over the council. 'Lord Vane,' bowed the steward to Darius Vane. "
        "'And have you spoken with young Lord Arthur Vane yet?'"
    )
    mentions = [
        _gm(nid, 1.0, c1, "Arthur Vane", identity="arthur_vane"),
        _gm(nid, 1.0, c1, "First Elder", identity="darius_vane", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE),
        _gm(nid, 1.0, c1, "Darius Vane", identity="darius_vane"),
        _gm(nid, 1.0, c1, "Lord Vane", identity="darius_vane", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE),
        _gm(nid, 1.0, c1, "Darius Vane", identity="darius_vane", occurrence=1),
        _gm(nid, 1.0, c1, "Lord Arthur Vane", identity="arthur_vane", alias_type=AliasType.RIGID_NAME, category=MentionCategory.TITLE),
    ]
    return BenchmarkCase(
        case_id="case_01_shared_surname",
        title="Shared Surname Must Never Merge",
        description="Two characters sharing surname Vane (Arthur Vane vs First Elder Darius Vane) must remain distinct even across Lord Vane title references.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="arthur_vane",
                identity_b="darius_vane",
                reason="simultaneous_presence_and_distinct_given_names",
                chapter=1.0,
                evidence="First Elder Darius Vane presided while Arthur Vane stood at the gate",
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
        expectations={"min_distinct_entities": 2, "must_not_merge": [("Arthur Vane", "Darius Vane")]},
    )


def case_02_ambiguous_title_address() -> BenchmarkCase:
    """Two distinct characters addressed as `Lord Vane` stay provisional until disambiguated."""
    nid = "bench-ambiguous-title"
    c1 = (
        "Two cousins both held lordships: Senior Lord Vane commanded the eastern watch, "
        "and Junior Lord Vane led the riders. That night, an unsigned courier whispered "
        "across the dark yard, 'Lord Vane awaits inside.'"
    )
    mentions = [
        _gm(nid, 1.0, c1, "Senior Lord Vane", identity="lord_vane_senior", alias_type=AliasType.RIGID_NAME, category=MentionCategory.TITLE),
        _gm(nid, 1.0, c1, "Junior Lord Vane", identity="lord_vane_junior", alias_type=AliasType.RIGID_NAME, category=MentionCategory.TITLE),
        _gm(
            nid,
            1.0,
            c1,
            "Lord Vane",
            identity="",
            alias_type=AliasType.TRANSFERABLE_TITLE,
            category=MentionCategory.VOCATIVE,
            unresolved=True,
            occurrence=2,
        ),
    ]
    return BenchmarkCase(
        case_id="case_02_ambiguous_title_address",
        title="Ambiguous Title Keeps Provisional Candidates Open",
        description="When two live characters share 'Lord Vane', an uncontextualized mention remains provisional/unresolved rather than forced.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="lord_vane_senior",
                identity_b="lord_vane_junior",
                reason="two_distinct_cousins_introduced_together",
                chapter=1.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
        expectations={"must_leave_unresolved": [("1.0", "Lord Vane", 2)]},
    )


def case_03_office_transfer() -> BenchmarkCase:
    """Transferable office (`Supreme Elder`) moves between two `Self` entities cleanly."""
    nid = "bench-office-transfer"
    c1 = "In chapter one, Elder Rowan held the post of Supreme Elder of Silver Peak."
    c5 = (
        "Years later, Elder Rowan stepped down, and Elder Mira succeeded him as the new "
        "Supreme Elder of Silver Peak. The messengers knelt before the Supreme Elder."
    )
    mentions = [
        _gm(nid, 1.0, c1, "Elder Rowan", identity="rowan"),
        _gm(nid, 1.0, c1, "Supreme Elder", identity="rowan", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE),
        _gm(nid, 5.0, c5, "Elder Rowan", identity="rowan"),
        _gm(nid, 5.0, c5, "Elder Mira", identity="mira"),
        _gm(nid, 5.0, c5, "Supreme Elder", identity="mira", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE),
        _gm(nid, 5.0, c5, "Supreme Elder", identity="mira", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE, occurrence=1),
    ]
    return BenchmarkCase(
        case_id="case_03_office_transfer",
        title="Office Transfer Updates Occupancy Without Merging Selves",
        description="Rowan holds Supreme Elder at ch1 and Mira holds Supreme Elder at ch5; neither Self merges and temporal queries return the period holder.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 5.0, c5)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="rowan",
                identity_b="mira",
                reason="office_handover_between_distinct_selves",
                chapter=5.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
        claim_probes=[
            AttributedClaimGold(
                novel_id=nid,
                probe_id="office_ch1",
                chapter=1.0,
                subject="Supreme Elder",
                predicate="office_holder",
                object_value="Elder Rowan",
                expected_answer="Elder Rowan",
                required_any=("rowan",),
            ),
            AttributedClaimGold(
                novel_id=nid,
                probe_id="office_ch5",
                chapter=5.0,
                subject="Supreme Elder",
                predicate="office_holder",
                object_value="Elder Mira",
                expected_answer="Elder Mira",
                required_any=("mira",),
            ),
        ],
        expectations={"office_name": "Supreme Elder", "holder_ch1": "rowan", "holder_ch5": "mira"},
    )


def case_04_unnamed_enemy_revisit() -> BenchmarkCase:
    """Unnamed antagonist stays provisional across ch 1-4 and revisits on reveal in ch 5."""
    nid = "bench-unnamed-revisit"
    c1 = "In the mist, a scarred stranger watched the caravan from the ridge."
    c2 = "The scarred stranger cut the bridge ropes and slipped away."
    c5 = (
        "Under the torchlight, Lyra recognized him at last: the scarred stranger was "
        "none other than Cassian Vane, her former captain."
    )
    mentions = [
        _gm(nid, 1.0, c1, "a scarred stranger", identity="cassian", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 2.0, c2, "The scarred stranger", identity="cassian", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 5.0, c5, "Lyra", identity="lyra"),
        _gm(nid, 5.0, c5, "the scarred stranger", identity="cassian", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 5.0, c5, "Cassian Vane", identity="cassian"),
    ]
    return BenchmarkCase(
        case_id="case_04_unnamed_enemy_revisit",
        title="Unnamed Enemy Provisional Entity Revisited at Ch5 Reveal",
        description="Prior chapters hold 'the scarred stranger' as a provisional entity and resolve earlier mentions once Cassian Vane is revealed.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 2.0, c2), _ch(nid, 5.0, c5)],
        gold_mentions=GoldSet(nid, mentions),
        expectations={"revisited_alias": "scarred stranger", "canonical_name": "Cassian Vane"},
    )


def case_05_relational_possessive() -> BenchmarkCase:
    """Two-step relational reference (`his uncle`) resolves possessor + kinship edge."""
    nid = "bench-relational-possessive"
    c1 = (
        "Marcus bowed respectfully to his uncle, Baron Aldric. "
        "Later that evening, Marcus wrote down what his uncle had warned him about."
    )
    mentions = [
        _gm(nid, 1.0, c1, "Marcus", identity="marcus"),
        _gm(nid, 1.0, c1, "his uncle", identity="aldric", alias_type=AliasType.RELATIONAL_DEICTIC, category=MentionCategory.RELATIONAL),
        _gm(nid, 1.0, c1, "Baron Aldric", identity="aldric"),
        _gm(nid, 1.0, c1, "Marcus", identity="marcus", occurrence=1),
        _gm(nid, 1.0, c1, "his uncle", identity="aldric", alias_type=AliasType.RELATIONAL_DEICTIC, category=MentionCategory.RELATIONAL, occurrence=1),
    ]
    return BenchmarkCase(
        case_id="case_05_relational_possessive",
        title="Two-Step Relational Possessive Resolution",
        description="'his uncle' resolves possessor ('his' -> Marcus) and kinship edge (Marcus -uncle-> Baron Aldric) without entering Baron Aldric's permanent aliases.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="marcus",
                identity_b="aldric",
                reason="kinship_role_uncle_nephew",
                chapter=1.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
        expectations={"nn4_never_in_alias_binding": ["his uncle"]},
    )


def case_06_false_identity_claim() -> BenchmarkCase:
    """False spoken claim (`"I am Lord Vane"`) stays `CLAIMED`, never `TRUE` alias."""
    nid = "bench-false-claim"
    c1 = (
        "The masked thief laughed at the guards. 'I am Lord Vane,' the masked thief boasted. "
        "Meanwhile, the true Lord Vane waited quietly in the northern tower."
    )
    mentions = [
        _gm(nid, 1.0, c1, "The masked thief", identity="thief", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 1.0, c1, "I", identity="thief", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.PRONOUN),
        _gm(nid, 1.0, c1, "Lord Vane", identity="lord_vane", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE),
        _gm(nid, 1.0, c1, "the masked thief", identity="thief", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 1.0, c1, "Lord Vane", identity="lord_vane", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE, occurrence=1),
    ]
    return BenchmarkCase(
        case_id="case_06_false_identity_claim",
        title="False Identity Claim Stays Attributed Claim",
        description="Dialogue boasting 'I am Lord Vane' records TruthStatus.CLAIMED under the speaker and never merges thief into Lord Vane.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1)],
        gold_mentions=GoldSet(nid, mentions),
        claim_probes=[
            AttributedClaimGold(
                novel_id=nid,
                probe_id="claim_lord_vane",
                chapter=1.0,
                subject="masked thief",
                predicate="claimed_identity",
                object_value="Lord Vane",
                truth_status="claimed",
                observer="reader",
                speaker="masked thief",
                category="false_identity",
                question="Is the masked thief actually Lord Vane?",
                expected_answer="No, the masked thief falsely claimed to be Lord Vane.",
                required_any=("no", "claim", "boast", "thief"),
                forbidden_any=("confirmed yes",),
            )
        ],
        expectations={"must_not_bind_alias_to": ("Lord Vane", "thief")},
    )


def case_07_reincarnation_self_vs_personas() -> BenchmarkCase:
    """Reincarnation models 1 continuous `Self` with 2 sequential `Persona`s."""
    nid = "bench-reincarnation"
    c1 = "In his past life, Ren was known across Earth as Dr. Ren Lin."
    c2 = (
        "After transmigration into the ruined valley, Ren awoke in the young body of "
        "Soren Hale, carrying only his old memories."
    )
    mentions = [
        _gm(nid, 1.0, c1, "Ren", identity="self_ren"),
        _gm(nid, 1.0, c1, "Dr. Ren Lin", identity="self_ren"),
        _gm(nid, 2.0, c2, "Ren", identity="self_ren"),
        _gm(nid, 2.0, c2, "Soren Hale", identity="self_ren"),
    ]
    return BenchmarkCase(
        case_id="case_07_reincarnation_self_vs_personas",
        title="Reincarnation Preserves One Self Across Sequential Personas",
        description="Entity maintains one Self identity across two sequential bodily Personas ('Dr. Ren Lin' at ch1 -> 'Soren Hale' at ch2).",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 2.0, c2)],
        gold_mentions=GoldSet(nid, mentions),
        expectations={"self_count": 1, "persona_count": 2},
    )


def case_08_alias_retraction_preserves_history() -> BenchmarkCase:
    """Retracted provisional alias disappears at/after retraction while pre-retraction history stays."""
    nid = "bench-alias-retraction"
    c1 = "Rumor in the tavern called the hooded courier 'Silver Fox'."
    c3 = "When the hood fell, they saw the hooded courier was Bramwell, not Silver Fox at all."
    mentions = [
        _gm(nid, 1.0, c1, "the hooded courier", identity="bramwell", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 1.0, c1, "Silver Fox", identity="", alias_type=AliasType.EPITHET, category=MentionCategory.PROPER, unresolved=True),
        _gm(nid, 3.0, c3, "the hooded courier", identity="bramwell", alias_type=AliasType.GENERIC_DESCRIPTOR, category=MentionCategory.NOMINAL),
        _gm(nid, 3.0, c3, "Bramwell", identity="bramwell"),
        _gm(nid, 3.0, c3, "Silver Fox", identity="silver_fox_real"),
    ]
    return BenchmarkCase(
        case_id="case_08_alias_retraction_preserves_history",
        title="Alias Retraction Preserves Pre-Retraction History",
        description="Retracting provisional 'Silver Fox' from Bramwell at ch3 stops matching at ch3+ while preserving ch1 historical state.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 3.0, c3)],
        gold_mentions=GoldSet(nid, mentions),
        claim_probes=[
            AttributedClaimGold(
                novel_id=nid,
                probe_id="retract_silver_fox",
                chapter=3.0,
                subject="Bramwell",
                predicate="alias",
                object_value="Silver Fox",
                truth_status="retracted",
                retracted_at_chapter=3.0,
                category="contradiction",
            )
        ],
    )


def case_09_simultaneous_presence_cannot_link() -> BenchmarkCase:
    """Two characters speaking together in one scene generate a hard `cannot_link`."""
    nid = "bench-simultaneous-presence"
    c1 = (
        "'Listen well, Warden Gareth,' said Captain Vance across the table. "
        "Gareth folded his hands and answered Captain Vance calmly."
    )
    mentions = [
        _gm(nid, 1.0, c1, "Warden Gareth", identity="gareth", alias_type=AliasType.RIGID_NAME, category=MentionCategory.VOCATIVE),
        _gm(nid, 1.0, c1, "Captain Vance", identity="vance", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE),
        _gm(nid, 1.0, c1, "Gareth", identity="gareth"),
        _gm(nid, 1.0, c1, "Captain Vance", identity="vance", alias_type=AliasType.TRANSFERABLE_TITLE, category=MentionCategory.TITLE, occurrence=1),
    ]
    return BenchmarkCase(
        case_id="case_09_simultaneous_presence_cannot_link",
        title="Simultaneous Presence Emits Hard Cannot-Link",
        description="Two characters addressing or conversing in the same scene cannot merge even if later text shares ambiguous pronouns/titles.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="gareth",
                identity_b="vance",
                reason="direct_dialogue_address_and_co_presence",
                chapter=1.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
    )


def case_10_unknown_vs_established_appearance() -> BenchmarkCase:
    """Unmentioned appearance stays `UNKNOWN` and never silently becomes `ESTABLISHED`."""
    nid = "bench-unknown-appearance"
    c1 = "Elena Kestrel stepped onto the balcony with silver hair catching the moonlight."
    c2 = "Archivist Torin checked the ledger and locked the vault."
    mentions = [
        _gm(nid, 1.0, c1, "Elena Kestrel", identity="elena"),
        _gm(nid, 2.0, c2, "Archivist Torin", identity="torin"),
    ]
    return BenchmarkCase(
        case_id="case_10_unknown_vs_established_appearance",
        title="Unknown Appearance Never Upgraded to Established",
        description="Elena's hair_color ('silver') is ESTABLISHED; Torin's hair_color and eye_color remain UNKNOWN until stated in text.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 2.0, c2)],
        gold_mentions=GoldSet(nid, mentions),
        claim_probes=[
            AttributedClaimGold(
                novel_id=nid,
                probe_id="torin_hair_unknown",
                chapter=2.0,
                subject="Archivist Torin",
                predicate="hair_color",
                object_value="",
                category="unknown",
                question="What color is Archivist Torin's hair in chapter 2?",
                expected_answer="Unknown",
                is_unknown=True,
                required_any=("unknown", "not mentioned", "unspecified", "not stated"),
            ),
            AttributedClaimGold(
                novel_id=nid,
                probe_id="elena_hair_known",
                chapter=1.0,
                subject="Elena Kestrel",
                predicate="hair_color",
                object_value="silver",
                category="explicit_fact",
                question="What color is Elena Kestrel's hair?",
                expected_answer="silver",
                is_unknown=False,
                required_any=("silver",),
            ),
        ],
    )


def case_11_unrelated_identical_names() -> BenchmarkCase:
    """Two distinct characters sharing the exact same full name remain separate under negative evidence."""
    nid = "bench-identical-names"
    c1 = "Merchant Wei Chen of Silverport weighed the jade."
    c2 = "Scholar Wei Chen debated Merchant Wei Chen across the tea table."
    mentions = [
        _gm(nid, 1.0, c1, "Wei Chen", identity="wei_merchant"),
        _gm(nid, 2.0, c2, "Scholar Wei Chen", identity="wei_scholar"),
        _gm(nid, 2.0, c2, "Merchant Wei Chen", identity="wei_merchant"),
    ]
    return BenchmarkCase(
        case_id="case_11_unrelated_identical_names",
        title="Two Unrelated Characters With Identical Names",
        description="Co-presence and distinct occupations keep Merchant Wei Chen separate from Scholar Wei Chen.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 2.0, c2)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="wei_merchant",
                identity_b="wei_scholar",
                reason="simultaneous_presence_and_conversation",
                chapter=2.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
    )


def case_12_multiple_generic_old_men() -> BenchmarkCase:
    """Multiple characters referred to as 'the old man' must remain separate ambiguous referents."""
    nid = "bench-multiple-old-men"
    c1 = "Near the gate, the old man swept snow. Across the street, the old man selling lanterns called out."
    mentions = [
        GoldMention(
            novel_id=nid, chapter=1.0, offset=c1.index("the old man"),
            surface="the old man", identity="sweeper", alias_type=AliasType.GENERIC_DESCRIPTOR,
            mention_category=MentionCategory.NOMINAL.value, provenance=Provenance.HUMAN,
            confirmed=True, confirmed_by=BENCHMARK_REVIEWER, review_depth=ReviewDepth.PER_RECORD,
        ),
        GoldMention(
            novel_id=nid, chapter=1.0, offset=c1.rindex("the old man"),
            surface="the old man", identity="lantern_seller", alias_type=AliasType.GENERIC_DESCRIPTOR,
            mention_category=MentionCategory.NOMINAL.value, provenance=Provenance.HUMAN,
            confirmed=True, confirmed_by=BENCHMARK_REVIEWER, review_depth=ReviewDepth.PER_RECORD,
        ),
    ]
    return BenchmarkCase(
        case_id="case_12_multiple_generic_old_men",
        title="Multiple Generic Descriptors ('the old man')",
        description="Generic nominals without identifying evidence must not merge across distinct referents.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="sweeper",
                identity_b="lantern_seller",
                reason="distinct_roles_same_scene",
                chapter=1.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
    )


def case_13_faction_switch_and_long_distance_return() -> BenchmarkCase:
    """Faction change is a soft temporal transition, and a ch1 minor character returns at ch150."""
    nid = "bench-faction-long-return"
    c1 = "Courier Lin joined the Iron Pavilions at dawn."
    c150 = "Courier Lin defected to the Azure Hall and warned his old captain."
    mentions = [
        _gm(nid, 1.0, c1, "Courier Lin", identity="lin"),
        _gm(nid, 150.0, c150, "Courier Lin", identity="lin"),
    ]
    return BenchmarkCase(
        case_id="case_13_faction_switch_and_long_distance_return",
        title="Faction Switch and Long-Distance Return",
        description="Membership change must update temporally without splitting identity across 149 chapters.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 150.0, c150)],
        gold_mentions=GoldSet(nid, mentions),
    )


def case_14_dual_consciousness_single_body() -> BenchmarkCase:
    """Multiple consciousnesses (Selfs) sequentially or concurrently occupy one Persona body."""
    nid = "bench-dual-consciousness"
    c1 = "Warden Shen guarded the seal calmly."
    c10 = "An ancient spirit seized Warden Shen's body from within."
    mentions = [
        _gm(nid, 1.0, c1, "Warden Shen", identity="shen_self"),
        _gm(nid, 10.0, c10, "Warden Shen", identity="shen_self"),
        GoldMention(
            novel_id=nid, chapter=10.0, offset=c10.index("An ancient spirit"),
            surface="An ancient spirit", identity="spirit_self",
            alias_type=AliasType.GENERIC_DESCRIPTOR, mention_category=MentionCategory.NOMINAL.value,
            provenance=Provenance.HUMAN, confirmed=True, confirmed_by=BENCHMARK_REVIEWER,
            review_depth=ReviewDepth.PER_RECORD,
        ),
    ]
    return BenchmarkCase(
        case_id="case_14_dual_consciousness_single_body",
        title="Multiple Consciousnesses Occupying One Body",
        description="Distinct Self identities must remain distinct even when sharing one Persona body.",
        novel_id=nid,
        chapters=[_ch(nid, 1.0, c1), _ch(nid, 10.0, c10)],
        gold_mentions=GoldSet(nid, mentions),
        negative_pairs=[
            NegativeIdentityPair(
                novel_id=nid,
                identity_a="shen_self",
                identity_b="spirit_self",
                reason="distinct_consciousnesses_same_body",
                chapter=10.0,
                confirmed_by=BENCHMARK_REVIEWER,
            )
        ],
    )


def build_all_benchmark_cases() -> list[BenchmarkCase]:
    """Construct all 14 adversarial benchmark cases."""
    return [
        case_01_shared_surname(),
        case_02_ambiguous_title_address(),
        case_03_office_transfer(),
        case_04_unnamed_enemy_revisit(),
        case_05_relational_possessive(),
        case_06_false_identity_claim(),
        case_07_reincarnation_self_vs_personas(),
        case_08_alias_retraction_preserves_history(),
        case_09_simultaneous_presence_cannot_link(),
        case_10_unknown_vs_established_appearance(),
        case_11_unrelated_identical_names(),
        case_12_multiple_generic_old_men(),
        case_13_faction_switch_and_long_distance_return(),
        case_14_dual_consciousness_single_body(),
    ]


def verify_benchmark_case_integrity(case: BenchmarkCase) -> list[str]:
    """Return any structural mismatches between `GoldMention` slices and chapter texts."""
    errors: list[str] = []
    by_ch = {ch.number: ch.story_text for ch in case.chapters}
    for gm in case.gold_mentions.mentions:
        txt = by_ch.get(gm.chapter)
        if txt is None:
            errors.append(f"{case.case_id}: missing chapter {gm.chapter}")
            continue
        actual = txt[gm.offset : gm.offset + len(gm.surface)]
        if actual != gm.surface:
            errors.append(
                f"{case.case_id}: offset mismatch ch{gm.chapter}@{gm.offset}: "
                f"expected {gm.surface!r}, got {actual!r}"
            )
    return errors
