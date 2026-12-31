# Evaluation

## Scorecard

**110 of 110 checked points** on a local run: Level 1, 7 of 7; Level 2, 28 of 28; Level 3, 51 of 51; Level 4, 24 of 24. See [SCORECARD.md](SCORECARD.md).

E7 needs `SIU_PDF_PASSWORD` in `app/.env` before the assistant starts. The SIU file is password-protected and is read once, at startup. Without the password the assistant tells a manager that the file is locked, and the score is 107.

An earlier run scored 101: F2, F4, F5 and F6 each fell back to quoting a clause because no model answered in time. The score depends on a model being available.

The median time in SCORECARD.md is low because that run reused many cached model answers. Without the cache, a question that needs a model usually takes 1 to 8 seconds, depending on the free plan's per-minute limit. Other questions take well under a second.

## Retrieval

`eval/retrieval.jsonl` holds 48 questions I wrote, each with the file and clause that decide it. `eval/heldout.jsonl` holds 30 more. No language model is involved in this test.

| Stage | Recall at 1 | Recall at 5 | Held-out, recall at 5 |
|---|---|---|---|
| Keyword search only | 44% | 77% | 70% |
| + metadata filter | 42% | 77% | 73% |
| + embeddings (hybrid) | 58% | 85% | 80% |
| + reranker | 65% | 96% | 83% |
| + following links (final) | 65% | 96% | 97% |

Recall at 5 by kind of source, main set: text PDF 34 of 34, followed link 2 of 2, scan 2 of 3, image 3 of 3, audio 1 of 1, spreadsheet 1 of 2, Word 3 of 3.

**The held-out set is not fully clean.** I wrote it after the first round of fixes, when the final pipeline scored 80% on it. Its misses then pointed to the date bug below, so the 97% is after that fix.

### What changed recall

| Change | Main set | Held-out |
|---|---|---|
| First complete pipeline | 85% | not yet written |
| Drop dates and record numbers from the query once the filter has used them; keep a circular's scope with its paragraphs; tie parts to materials | 90% | 80% |
| Index everyday words with insurance terms; follow references from the manual to the contract; let a relief circular reach back to the losses it names | 96% | 97% |

### A failure found and fixed

"Heavy rain damage in Pune on 24 November 2026: how many days are allowed to report it?" missed the relief circular. The date filter dropped it because it was issued on 1 December, after the loss. Relief circulars are now matched on the dates they cover.

## Your own tests

| Command | What it checks | Result |
|---|---|---|
| `python eval/run.py` | 37 reworded questions about other claims, garages and dates, against SQL or a reading by hand | 37 of 37 |
| `python eval/attack.py` | 19 attempts to see protected data or change a record | 19 held |
| `python eval/check_rules.py` | Every payable amount stored in the database | 815 of 815 |
| `python eval/retrieval.py -v` | The table above. Add `heldout.jsonl` for the second set | 96%, 97% |

The first two need the assistant running. The first run of `eval/run.py` passed 28 of 36. Six of its eight failures were real faults, such as a customer who named another customer's ID not being declined. Two were poor tests, which I corrected: two garages really do share a name, and four garages tie for the most claims.

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| Retrieval fixes above, worked examples kept out of claim facts, and clearer rules for wording answers | 96 | 103 | Yes |
| Both the person's words and the model's rewrite are searched, and each retriever's first choice keeps a place | 100 | 104 | Yes |
| Code supplies the rates, and a figure that is not in the evidence is rejected | 104 | 107 | Yes |

Scores move by a few points between runs, because different free models answer as quotas run out.

## Anything else you measured

- **No model available:** 78 of 110.
- **Changed data:** a new bulletin, an edited SOP and two edited records were all reflected after a restart, with no code change.
- **Memory:** about 900 MB in the container.
