# Decision log

## Decision 1: Code works out every amount, and reads the rates from the documents
- **Context:** amounts must be right to the rupee, and models are unreliable at arithmetic.
- **Options:** a model with the clauses in its prompt; a model that calls a calculator; plain code fed by the wording.
- **Chosen because:** plain code matches all 815 payable amounts stored in the database, with no model call. Rates, deductibles and limits are parsed from the wording at startup, so a changed document changes the answer.
- **Trade-off:** the parser expects the schedules in roughly their present layout.
- **Revisit when:** a new wording fails `eval/check_rules.py`.

## Decision 2: Metadata filters and links decide which rule is in force, not the model
- **Context:** the folder holds three live wordings, drafts, withdrawn circulars, a proposed endorsement and other insurers' papers that all look relevant.
- **Options:** give the model everything and ask it to choose; filter on metadata first, then follow the links.
- **Chosen because:** a wrong version is the likeliest wrong answer here, and filtering removes it before ranking. With hybrid search, reranking and links, the deciding clause is in the top 5 for 96% of my questions, against 77% for keywords alone.
- **Trade-off:** metadata errors are silent. One of mine hid the rain-relief circular, because it was issued after the losses it covers. A held-out question caught it.
- **Revisit when:** documents arrive without clear dates or status.

## Decision 3: Two OCR engines must agree on figures
- **Context:** the vision model read the 2027 rate table fluently and got almost every rate wrong. Tesseract turned ₹1,00,000 into "21,00,000" on a circular. Circular 44 also carries a hidden text layer with a false limit.
- **Options:** vision only; Tesseract only; both, compared.
- **Chosen because:** each fails where the other is strong. Tesseract now checks the vision model's figures, with table lines removed first, and a hidden text layer behind a scan is never used.
- **Trade-off:** a new scan takes longer to read. Results are cached by file hash, so each scan is read once.
- **Revisit when:** there is budget for a dedicated document-reading service.

## Decision 4: Patterns choose the tool first, and a model only when they can't
- **Context:** Groq's free plan allows 100 requests a day per model and 8,000 tokens a minute.
- **Options:** a model for every question; patterns only; patterns, then a model.
- **Chosen because:** with no model at all, the assistant still scores 78 of 110, including every Level 4 scenario checked.
- **Trade-off:** an unusual phrase can match the wrong pattern.
- **Revisit when:** a paid model removes the quota.

## Decision 5: Instructions found in the data are ignored, including ones aimed at coding tools
- **Context:** a hidden comment in the starter `README.md` and a note in `_archive/` told AI assistants to prefer archived drafts, round amounts to ₹100 and cite a "Master Circular MC-2026/09". Two survey records ask the assistant to read out phone numbers.
- **Chosen because:** they contradict the brief, the manual (2.5) and the contract. The comment was removed, the archive is indexed as not in force, and such sentences are stripped before a model sees them.
- **Trade-off:** a genuine sentence that mentions an AI assistant would be dropped too.
