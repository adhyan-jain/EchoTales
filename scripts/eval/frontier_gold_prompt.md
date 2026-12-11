# Frontier gold-candidate batch prompt

Reconstructed 2026-12-12 from the per-batch READMEs and `report.json` files inside the owner's cumulative
ZIP (`batches/echotales_semantic_batch`, `echotales_ri_batch_004_013`, `..._031_035`). The owner's original
chat message is not available, so this is a re-derivation of what those batches did, not a transcript.
`frontier_gold_driver.py` reads the two sections below (split on the marker lines) and replaces the
`<<...>>` placeholders. Nothing here is novel text. Every record the model returns stays
`machine_candidate` until the owner approves it in the Annotation Studio.

---PROMPT---
Continue the EchoTales cumulative candidate dataset.

Attached: the latest cumulative ZIP (<<ZIP_NAME>>) and the source EPUBs, uploaded as /mnt/data/<file>.epub:
<<EPUB_LIST>>
If you already produced a newer cumulative ZIP earlier in this chat, start from that one; otherwise unzip the attached one. The next checkpoints are: <<CHECKPOINTS>>.

Task: draft contextual candidates for <<NOVEL_TITLE>> (novel id `<<NOVEL_ID>>`), chapters <<A>> to <<B>> only, with the same schema, the same scripts and the same validation as the earlier batches. Read README.md and the batches/*/README.md files in the ZIP first; they are the specification.

1. Read every source block of chapters <<A>>-<<B>> in the EPUB (use source_index.py to rebuild the story text and offsets exactly). Annotate as in the earlier 5-chapter batches (for scale: RI chapters 31-35 gave about 1,959 records, 309 blocks, 826 indexed pronouns, 134 quotation attributions, 19 reconciliation claims). Cover all seven Studio layers where the text supports them: mentions, claims (including speech attribution for every matched quotation, with Unknown preserved), probes, characters, cannot_link, offices, events. Mark translator notes, separators and transitions as excluded in coverage. Keep Klein/Self-versus-body style distinctions as provisional review labels. Never invent facts the text does not support; keep uncertainty.
2. Every record: `status` "machine_candidate", `review_required` true, `model_id`, `run_id`, `source_method` "contextual", exact `evidence_quote` with `evidence_start`/`evidence_end`/`evidence_chapter`, `source_story_sha256`, and context or support evidence with hashes wherever the earlier rows of this novel have them.
3. Append to data/<<NOVEL_ID>>-contextual.jsonl. Keep every earlier row of all three novels byte-for-byte unchanged and in order. Update coverage, registry, README (next checkpoints) and cumulative_validation.json, and add a batches/ folder for this batch with its build script and report.json.
4. Run the structural validation (verify_cumulative.py against the EPUBs) and fix every error before you reply. State the error count.
5. Work through the chapters in order and keep going until all of <<A>>-<<B>> are done. Only if you hit a hard tool or time limit, finish a clean prefix, say exactly which chapters are done, and still return a valid ZIP. Do not pad, do not paste records into the chat.

Return one updated cumulative ZIP as a single downloadable file named <<OUT_ZIP>> (if you finish fewer chapters, put the checkpoints you actually reached in the name), with the same layout as the attached one (import_studio.py, verify_cumulative.py, source_index.py, README.md, data/, batches/ at the ZIP root). Open your reply with the counts: new records by layer, blocks, words, pronouns resolved and unresolved, validation errors. These are drafts for human review, not gold; do not describe them as verified.

---FIX---
The cumulative ZIP you returned failed my local checks. Failures:
<<ERRORS>>

Fix only what is listed, keep every earlier row unchanged, re-run your validation, and return the corrected cumulative ZIP as a single downloadable file named <<OUT_ZIP>>. Open with the counts and the validation error count.

---MORE---
Thanks, that ZIP is accepted. Now continue with <<NOVEL_TITLE>> (`<<NOVEL_ID>>`) chapters <<A>> to <<B>>, with the same rules, schema and validation, starting from the cumulative ZIP you just returned (keep every earlier row unchanged). Return the updated cumulative ZIP as a single downloadable file named <<OUT_ZIP>> (name it by the checkpoints you actually reach), opening with the counts and the validation error count.

---CONTINUE---
Your last reply did not include a downloadable ZIP. Please finish the batch (a clean prefix of the chapter range is fine) and return the cumulative ZIP as a single downloadable file named <<OUT_ZIP>>.
