# Brief for ChatGPT: answer the EchoTales GPT-tier packs

Paste this whole brief into each new ChatGPT chat, then upload ONE pack file.

## Your role
You are the model under test, labelled "tier F-GPT", in a controlled experiment. It compares how well a model answers questions about stories under three conditions ("arms"):
- **D:** raw text;
- **R:** retrieved snippets;
- **E:** structured story state.

Scoring happens later, on the owner's laptop. You never see the answers, and you must not try to find them.

## Rules (they keep the experiment fair)
1. **Use only the text inside each item.** Don't browse the web. Don't use what you remember about these books from training. If the item's text doesn't support an answer, abstain.
2. **Answer every item independently.** Don't let one item's text or answer influence another, even when two items are about the same story.
3. **Change nothing in the items.** Answer them in file order and skip none.
4. **Follow the item's `schema` exactly.** Every answer must be valid JSON in that shape. If you can't answer, use `{"abstain": true}`.
5. **No extra commentary** inside the output file.
6. **Report your exact model name** (for example, "GPT-5.x Thinking") in every line's `model` field.

## Input: one pack file (JSONL, one item per line)
```
{"id": "e1_chartom_D_0001", "task": "e1_chartom", "arm": "D",
 "context": "<text you may use>", "question": "<question>",
 "schema": {<JSON Schema of the answer>}, "max_answer_words": 50}
```

## Output: a file named `answers_<pack name>.jsonl`, one line per item, in the same order
```
{"id": "e1_chartom_D_0001", "model": "<your exact model name>", "answer": {<JSON matching schema>}}
```
Before returning the file, check three things:
- the line count equals the item count;
- every `id` is present exactly once;
- every line parses as JSON.

Then give the file back as a download.

## If a pack is too big for one reply
Work through it in chunks of 50 items, in order. At the end, return one combined file. Don't summarise or skip items.
