# EchoTales product requirements (PRD)

What the product must do and how we know it is good enough. How it is built: [`architecture.md`](architecture.md).
Why choices were made: [`decisions.md`](decisions.md). What was tried: [`../EVOLUTION.md`](../EVOLUTION.md).
Kept current while working (D95). Last updated: 2026-12-27.

## Goal
Turn a novel or web novel into a comic people want to keep reading. The bar is great published manga and manhwa, not our
own earlier output (owner, 2026-12-26).

## Who it is for
Readers and authors without technical skill, on an ordinary laptop. The first user is the owner.

## What it must make
| # | Requirement | State |
|---|---|---|
| R1 | Page manga and vertical manhwa from the same story decisions, each with its own layout rules | page and strip export exist; no separate rules yet |
| R2 | Colour first, in one steady look per series that the user can change | editable style sheet per novel built (D97), not yet drawn with |
| R3 | Decisions about how to tell the story: what to show, hold back, enlarge or skip | missing in the current route; being tested (D94) |
| R4 | The same person looks the same in every panel, and different people look different | partly |
| R5 | The same place looks the same each time | plates exist on `sprint-ri` only |
| R6 | True to the book: right speaker, no invented events, no early spoilers | partly |
| R7 | A whole chapter with nobody helping, then a whole volume (Reverend Insanity volume 1, 199 chapters) | not reached at the wanted quality |
| R8 | Works on novels of different kinds, with no rules written for one novel | required of every change |
| R9 | Audiobook, then anime | later; not worked on now |

## Limits that do not move
- One laptop graphics card with at most 8 GB; models never spill into system memory.
- No paid services or subscriptions in the finished product. Frontier models may help during development only.
- Novels are supplied by the user, never shipped or committed, and never sent to outside services without approval.
- Sharing with a community is optional and off by default.

## How we judge it
1. Readers choose between two versions: "Which one makes you want to read on?" The main measure.
2. Programs check facts only: who is there, who speaks, broken hands or faces, stray text. They do not judge storytelling.
3. Final proof is on chapters never used for development: 34, 110, 141 and 185.

## Next gates
| Gate | Pass mark | State |
|---|---|---|
| Python CI baseline | GitHub Python check passes with coverage preserved | merged at `7e92c83e`, [4,624 passed](https://github.com/adhyan-jain/EchoTales/actions/runs/52078695675) |
| Test 1: better decisions, same drawing | best plan beats text order in 5 or 6 of 6 scenes | tools and hand-written plans ready; local director's first run repeats one view and drops endings (EVOLUTION 4.222); 73 of 93 sketches picked, 20 have one try left, waiting for the card (EVOLUTION 4.228) |
| Test 2: a professional's decisions, our drawing | at least 22 of 24 shots usable, and the owner would keep reading | tools built; third way changed before drawing (EVOLUTION 4.222); character and place pictures picked; first run stopped in its memory check, fix merged but not yet tried on the card (EVOLUTION 4.226) |
| One full chapter in both formats, nobody helping | owner picks | waits for both tests |
| Held-out chapters, then the volume | owner picks | waits |

## Not in scope now
Cloud runs, community features, audio, anime, new research on the knowledge graph for its own sake.
