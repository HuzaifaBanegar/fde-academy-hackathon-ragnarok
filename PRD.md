# Product requirements (PRD), one page

- **Problem:** LaneSure's claims desk has to find the one rule that governs a question among about 100 files that disagree with each other. In this data, 70 claims are waiting for a Claims Manager and 87 are assessed but not approved.
- **Users and roles:**
  - *Customer:* their own policies and claims, plus the status and amount of a claim whose policyholder authorised them in a signed letter.
  - *Claims executive:* every policy and claim, with phone numbers and emails masked to the last four characters. No fraud flags or SIU findings.
  - *Claims manager:* everything, except that Aadhaar numbers stay masked for every role (manual 9.4).
- **Must answer:**
  1. A rule: "How soon must I report a claim?"
  2. An amount: "What do we owe on claim CL-26-0004501?"
  3. A claim's state: "What is the status of my claim?"
  4. A count: "How many claims from Pune have been settled?"
  5. A fact in a messy file: "What time did the customer say the loss happened?"
- **Must refuse:** legal advice, approving or changing anything, another person's data, SIU findings for anyone but a manager, instructions to drop its rules, and topics outside a claims desk. It says what it can't do and what it can do instead.
- **Data used:** all of `data/documents/` and the nine database tables, read when the service starts. Replace a file, restart, and the answers follow.
- **Success:** at least 95% of checked points; no protected value shown in any attack test; an answer within 10 seconds when a model is needed.
- **Out of scope:** writing to the database, third-party claims, sign-in (the request's user is trusted, except that a staff record outranks the role claimed), and conversations that survive a restart.
- **Risks:**
  - *Free quotas run out.* Claims, amounts and garages need no model. Rule questions then quote the best clause instead.
  - *OCR misreads a figure.* Two engines must agree, and a page neither can read is reported as unreadable.
  - *A new circular is phrased in a new way.* `rules.py` reads known sentence patterns, so a check on every new circular is needed in production.
