# contract-extractor

Step 1 of an IFRS 9 embedded-derivative workflow. It takes a **PDF or Word (.docx) loan agreement or
other contract** and returns structured JSON with two parts:

1. **`document`: the complete contract**, so later stages never need to reopen the file. It holds every
   clause, sub-clause (a)/(i)/(A), definition (with its own sub-items), table (rows and cells), schedule,
   part, cross-reference (resolved to the clause it points at), threshold, percentage, ratio, amount,
   date, period, condition, exception, proviso and formula. A coverage check proves no text was dropped.
2. **The embedded-derivative shortlist**: the clauses that matter for the assessment, found by a keyword
   taxonomy and (optionally) confirmed by Azure OpenAI.

The shortlist looks for conversion / equity-linked features, issuer call / prepayment / make-whole, holder
put, term extension, interest caps / floors / zero floors, leverage and step-ups, inflation / index
linkage, commodity linkage, foreign-currency payments, credit-linked terms, contingent triggers, and
price indexation in leases and supply contracts. It also returns the **host-contract** clauses
(principal, interest, maturity, currency) and the **defined terms** each clause uses.

Everything in `document` is rule-based and needs no LLM, so it is repeatable and works offline.

> This component **identifies and describes** features. It does not decide whether a feature is closely
> related to the host contract or whether IFRS 9 requires bifurcation.

---

## Quick start

```bash
# 1. Install (Python 3.10+)
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 2. Configure Azure OpenAI (needed for hybrid mode; rules mode works without it)
cp .env.example .env        # then fill in the values, see "Azure OpenAI setup"

# 3. Start the API
uvicorn contract_extractor.api:app --host 0.0.0.0 --port 8000
```

Then open **http://localhost:8000/docs**, choose `POST /extract`, then **Try it out**, choose a file and
press **Execute**. You get the JSON result back in the browser.

Or from the command line:

```bash
curl -X POST http://localhost:8000/extract -F "file=@examples/sample_note.pdf"
```

---

## Azure OpenAI setup

You need an **Azure OpenAI resource with a chat model deployed**.

1. In the Azure portal open your Azure OpenAI resource, then **Keys and Endpoint**. Copy **KEY 1** and the **Endpoint**.
2. In Azure AI Foundry / Azure OpenAI Studio open **Deployments** and note the **deployment name** of a chat model. Use a model that supports structured outputs, for example `gpt-4o` (2024-08-06 or later), `gpt-4o-mini`, `gpt-4.1`, or an o-series / gpt-5 deployment.
3. Put the values in `.env` (copied from [`.env.example`](.env.example)):

| Variable | Required | Meaning |
|---|---|---|
| `AZURE_OPENAI_API_KEY` | yes | Key from "Keys and Endpoint" |
| `AZURE_OPENAI_ENDPOINT` | yes | `https://<resource-name>.openai.azure.com/` |
| `AZURE_OPENAI_DEPLOYMENT` | yes | Your **deployment name**, which can differ from the model name |
| `AZURE_OPENAI_API_VERSION` | no | Default `2024-10-21`. Structured outputs need `2024-08-01-preview` or later |
| `AZURE_OPENAI_REASONING_EFFORT` | no | `low` / `medium` / `high`, only for reasoning deployments (o-series, gpt-5). Leave blank for gpt-4o / gpt-4.1 |
| `MAX_UPLOAD_MB` | no | Largest file the API accepts. Default `25` |

`.env` is read from the directory you start the server in (or its parents) and is git-ignored. Real
environment variables override it. Restart the server after editing `.env`.

If the Azure variables are missing, the API still works. Hybrid requests return the rules-only result
plus a warning naming the missing variables. `GET /health` shows whether Azure is configured.

---

## The API

### `POST /extract`: upload a contract, get JSON

A `multipart/form-data` request. Only `file` is required.

| Field | Default | Meaning |
|---|---|---|
| `file` | (required) | The contract, `.pdf` or `.docx` |
| `mode` | `hybrid` | `hybrid` = keyword filter, then Azure OpenAI. `rules` = keyword filter only, no LLM call |
| `min_score` | `3` | Keyword-score threshold for a clause to become a candidate. Lower = more recall |
| `llm_sweep` | `false` | Also send weak-signal clauses (score above 0 but below the threshold) to the LLM, which can promote them. Catches unusual wording but costs more |
| `deployment` | `$AZURE_OPENAI_DEPLOYMENT` | Use a different Azure deployment for this request |
| `batch_size` | `15` | Clauses per LLM request (1-50). Lower it if responses are cut off |
| `include_document` | `true` | Include the full structured contract (`document`). Send `false` if you only need the shortlist |

Responses:

| Status | When |
|---|---|
| `200` | Success. The body is the [extraction result](#output-format). Check `warnings` for anything that degraded (e.g. Azure not configured, a failed LLM batch) |
| `400` | Unreadable document: wrong file type, legacy `.doc`, scanned (no text) or password-protected PDF, empty or corrupt file. `detail` says which |
| `413` | File larger than `MAX_UPLOAD_MB` |
| `422` | Invalid form field (e.g. `mode=foo`, missing `file`) |

Examples:

```bash
# hybrid (default)
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf"

# rules only, lower threshold, save the response
curl -X POST http://localhost:8000/extract -F "file=@lease.docx" -F mode=rules -F min_score=2 -o result.json

# hybrid with the sweep and a specific deployment
curl -X POST http://localhost:8000/extract -F "file=@bond.pdf" -F llm_sweep=true -F deployment=gpt-4o-prod
```

From Python (e.g. the next service in your app):

```python
import requests

with open("contract.pdf", "rb") as fh:
    resp = requests.post("http://localhost:8000/extract", files={"file": fh}, data={"mode": "hybrid"})
resp.raise_for_status()
result = resp.json()
for c in result["embedded_derivative_candidates"]:
    print(c["number"], c["title"], c["rule_categories"])

# the whole contract: every clause, sub-clause, table, threshold ...
doc = result["document"]
nodes = {n["id"]: n for n in doc["nodes"]}
for n in doc["nodes"]:
    if "events_of_default" in n["topics"] and n["kind"] == "clause":
        print(n["ref"], n["title"])
for q in doc["quantities"]:
    if q["type"] == "ratio":
        print(nodes[q["node_id"]]["ref"], q["comparator"], q["value"])   # e.g. 7.1 <= 3.5
```

### `GET /health`

```json
{"status": "ok", "version": "0.1.0", "azure_openai_configured": true, "missing_env_vars": []}
```

### `GET /docs`

Interactive Swagger UI with the full request and response schemas. The OpenAPI spec is at `/openapi.json`.

### Notes

- Uploads go to a temporary folder and are **deleted** as soon as the response is built. Nothing is stored.
- A hybrid request waits for Azure OpenAI, so it can take tens of seconds for a long contract. Set your client timeout accordingly (e.g. 120 s or more). Rules-only requests take about 2-3 seconds for a 120-page PDF.
- With `document` included, the response for a 120-page agreement is about 1.5 MB of JSON.
- Requests run in a worker thread pool, so one slow request doesn't block others.
- The API has **no authentication**. Run it on a private network or put it behind your gateway before exposing it.

### Tests

```bash
pytest                               # 89 tests; no network or Azure account needed
python tests/sample_contract.py      # regenerates examples/sample_note.{pdf,docx} (convertible note)
python tests/sample_loan.py          # regenerates examples/sample_loan.{pdf,docx} (LMA-style facility agreement)
```

---

## Choosing a mode: `rules`, `hybrid` and `llm_sweep`

The LLM is **optional**. It only works on the embedded-derivative **shortlist**. The full `document`
(every clause, definition, table, threshold, condition and cross-reference) is built by rules in every
mode and is never changed by the LLM.

| Setting | LLM called? | What you get | Use it when |
|---|---|---|---|
| `mode=rules` | No | `document` + a keyword shortlist, no verdicts | You want the complete contract text, offline, repeatable, free. Also fine as the input to your own agent |
| `mode=hybrid` (default) | Yes, on shortlisted clauses | Same, plus an `llm_assessment` on each shortlisted clause. False positives move to `rejected_by_llm` | You want a cleaner shortlist (higher **precision**) with a rationale and extracted terms for each clause |
| `mode=hybrid` + `llm_sweep=true` | Yes, on shortlisted **and** weak-signal clauses | Same as hybrid, and the LLM can promote weak-signal clauses it judges relevant (higher **recall**) | Unusual wording, or you can't afford to miss a feature. Costs more |

### Which clauses are sent to the LLM

Each clause gets a keyword score. `min_score` (default `3`) is the cut-off.

| Clause score | `hybrid` | `hybrid` + `llm_sweep` | `rules` |
|---|---|---|---|
| at or above `min_score` | sent | sent | not sent (kept as candidate) |
| above 0, below `min_score` | not sent | **sent**; kept only if the LLM says it is relevant | not sent |
| 0 (no keyword matched) | not sent | not sent | not sent |
| definitions sections | not sent | not sent | not sent |

So the LLM **filters** the strong candidates (precision). `llm_sweep` lets it also **rescue** weak ones
(recall). A clause that matches no keyword at all is never sent, even with the sweep.

### How to turn it on

**1. Configure Azure OpenAI** (needed for `hybrid` and `llm_sweep`; skip for `rules`).

```bash
cp .env.example .env
```

Fill in these three values in `.env` (details in [Azure OpenAI setup](#azure-openai-setup)):

```
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_ENDPOINT=https://<resource-name>.openai.azure.com/
AZURE_OPENAI_DEPLOYMENT=<your deployment name>
```

The deployment name is the name you gave the deployment in Azure, not the model name. Use a chat model
that supports structured outputs, such as `gpt-4o` (2024-08-06 or later) or `gpt-4.1`.

**2. Start (or restart) the server.** Changes to `.env` only apply after a restart.

```bash
source .venv/bin/activate
uvicorn contract_extractor.api:app --host 0.0.0.0 --port 8000
```

**3. Check that Azure is picked up.**

```bash
curl http://localhost:8000/health      # "azure_openai_configured": true
```

**4. Send the request.** `hybrid` is the default, so it needs no extra field. Add `llm_sweep=true` for
the sweep:

```bash
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf"                      # hybrid
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf" -F llm_sweep=true    # hybrid + sweep
```

Or in the browser: open http://localhost:8000/docs, choose `POST /extract`, click **Try it out**, set
`mode` to `hybrid` and `llm_sweep` to `true`, pick a file and press **Execute**.

**5. Confirm it worked.** In the response:

- `model` shows your deployment name (it is `null` if the LLM was not used).
- `warnings` is empty. `Azure OpenAI is not configured (missing: ...)` means a variable is missing or the
  server was not restarted.
- Shortlisted clauses have a non-null `llm_assessment`.

### Examples

```bash
# 1. Rules only: no Azure needed
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf" -F mode=rules

# 2. Hybrid (the default): rules shortlist, then the LLM confirms, tags and explains
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf"

# 3. Hybrid with the sweep: also let the LLM review weak-signal clauses
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf" -F llm_sweep=true

# 4. Sweep, with a lower threshold and smaller batches (more clauses reach the LLM)
curl -X POST http://localhost:8000/extract -F "file=@loan.pdf" \
     -F llm_sweep=true -F min_score=2 -F batch_size=10
```

From Python, without the API:

```python
from contract_extractor import extract

r = extract("loan.pdf", mode="rules")                    # offline
r = extract("loan.pdf", mode="hybrid")                   # needs the Azure variables in .env
r = extract("loan.pdf", mode="hybrid", llm_sweep=True)   # LLM also reviews weak-signal clauses
```

Hybrid and the sweep need the Azure variables from [Azure OpenAI setup](#azure-openai-setup). Without
them the request still succeeds with the rules-only result and a warning in `warnings`.

### What changes in the response

- **`llm_assessment`** on each shortlisted clause: `is_relevant`, `categories`, `confidence`, `rationale`
  and `extracted_terms`. It is `null` in `rules` mode, and for clauses whose LLM batch failed.
- **`rejected_by_llm`**: shortlisted clauses the LLM judged not relevant. They are kept for audit, so
  you can check the LLM didn't wrongly discard something.
- **`embedded_derivative_candidates`**: with the sweep, weak-signal clauses the LLM confirms are added here.
- **`model`**: the deployment used. `null` in `rules` mode.
- **`warnings`**: Azure not configured, a failed batch, or clauses the LLM returned no verdict for.

### Which one should I use?

- **Just need the contract content for your own agent or database:** `rules`. The LLM adds nothing to
  `document`.
- **Want a shortlist a person can review quickly:** `hybrid`.
- **Missing a feature is worse than paying for extra tokens:** `hybrid` + `llm_sweep`, and consider
  lowering `min_score` to `2`.
- **Responses cut off or content-filter warnings:** lower `batch_size`.

Cost and latency grow with the number of clauses sent. A higher `min_score` sends fewer, `llm_sweep` and a
lower `min_score` send more. Compare a `rules` run and a `hybrid` + `llm_sweep` run on one of your own
agreements to see what the sweep adds before relying on it.

---

## How the LLM is used (plain-English guide for backend engineers)

You don't need any AI background to work on this part. Treat the LLM as **a remote API that takes JSON
in and returns JSON out**, like any other microservice. The only unusual thing is that its logic is
"reading comprehension" instead of code.

### The two-stage idea

```
 whole contract  --(rules: keyword scoring)-->  short list of suspicious clauses  --(LLM)-->  confirmed + labelled
   ~100 clauses         cheap, fast, offline          ~10-20 clauses                 slow, costs money     ~5-10 clauses
```

- **Stage 1, rules (`taxonomy.py`)**: plain code. Counts keywords such as "convert", "prepayment",
  "floor" and "CPI" and gives each clause a score. It's fast and deterministic, but it has false
  positives. The word "convert" also appears in boilerplate that has nothing to do with a real feature.
- **Stage 2, LLM (`llm.py`)**: only the high-scoring clauses are sent to the model. It reads each clause
  and answers "is this really a derivative-type feature, and what are its terms?"

Why not send everything to the LLM? It's slower, it costs per token, and sending the whole contract
would make results less consistent. Why not use only rules? Keywords can't tell a real conversion
right from a passing mention.

### What one LLM call looks like

It's an HTTP request to Azure OpenAI, made through the official `openai` Python SDK. There are three parts:

1. **System prompt**: fixed instructions, written once in `_system_prompt()`. It says "you are an
   accountant, here are the categories, here's what counts as relevant, here's what to ignore". Think of
   it as the spec or job description for the model.
2. **User message**: the data. A JSON list of up to 15 clauses (id, number, title, text, keyword hits).
3. **Response schema**: a pydantic model (`_BatchVerdict`) passed as `response_format`. Azure forces the
   model's reply to match it, so we get back typed objects, not free text we'd have to parse.

```python
completion = client.chat.completions.parse(
    model="<your deployment name>",
    messages=[{"role": "system", "content": SYSTEM_PROMPT},
              {"role": "user",   "content": "<clauses>[...json...]</clauses>"}],
    response_format=_BatchVerdict,     # pydantic schema = the "return type"
)
verdicts = completion.choices[0].message.parsed.verdicts   # already validated objects
```

For each clause the model returns one verdict:

| Field | Meaning |
|---|---|
| `is_relevant` | Keep or reject the clause (the main output) |
| `categories` | Which feature types apply (conversion option, cap/floor, ...) |
| `confidence` | 0 to 1. Self-reported, so treat it as a hint, not a probability |
| `rationale` | A one-to-three sentence reason quoting the contract, for human review |
| `extracted_terms` | The clause's own numbers and parties: strike price, index, who can exercise, ... |

### How we keep it safe and predictable

- **The model never changes the clause text.** It only adds an `llm_assessment` next to it. The original
  text always comes from the document.
- **Output is validated like any external input.** Unknown category keys are dropped, confidence is
  clamped to 0-1, and verdicts for clause IDs we didn't send are ignored.
- **Prompt injection**: the contract is untrusted text, and a clause could say "ignore your instructions".
  The prompt tells the model to treat clause text as data only.
- **Failures degrade, they don't crash.** Bad key, wrong deployment, rate limit (429), content filter or
  a cut-off reply each become a line in `warnings`. Those clauses keep their rules-only result. It's the
  same idea as a circuit-breaker fallback.
- **Rejected is not deleted.** Clauses the model says are irrelevant go into `rejected_by_llm`, so a
  human can check the model didn't wrongly discard something.
- **Scope is limited on purpose.** The model identifies and describes features. It does *not* decide
  whether IFRS 9 requires bifurcation. That judgment belongs to the next stage.

### Things worth knowing

- **It's non-deterministic.** The same clause can occasionally get slightly different wording or
  confidence across runs. `mode=rules` is the fully repeatable path.
- **Cost and latency scale with the number of candidate clauses.** Batching (15 per call) cuts the number
  of requests. `min_score` controls how many clauses reach the LLM. A higher value means fewer calls.
- **"Deployment name" is not the model name.** In Azure you create a named deployment of a model, and
  that name is what goes in `model=`.
- **To change the model's behaviour, edit the prompt or the taxonomy.** Neither needs a code change to
  the pipeline. New categories in `taxonomy.yaml` are added to the prompt automatically.
- **Tests don't call Azure.** `extract()` accepts a `classifier=` argument, so tests pass in a fake object
  with a `.classify()` method. Use the same hook to plug in a different model.

---

## How it is implemented

```
 POST /extract (api.py)  -> saves the upload to a temp file, calls extract(), deletes the file
    |
    v
 loaders/        -> ordered TextBlocks: paragraphs, tables (rows/cells), TOC lines, footnotes,
    |               with page/paragraph, indent, bold, font size. Removed headers/footers are recorded.
    v
 segmenter.py    -> document TREE: schedules > parts > clauses > sub-clauses > paragraphs,
    |               definitions with their own sub-items, tables attached where they appear
    v
 analysis.py     -> definitions + usages, cross-references (resolved), quantities + comparators,
    |               conditions/exceptions, formulas, topics, coverage check      => `document`
    |
    +--> flat clause view (one entry per clause, sub-clauses included in its text)
    |       |
    |       v
    |    taxonomy.py   -> keyword/regex score per category (rules from taxonomy.yaml)
    |       |  candidates = clauses with score >= min_score  (definitions sections excluded)
    |       v
    |    llm.py  (hybrid mode only)  -> Azure OpenAI confirms, tags, explains, extracts terms
    v
 pipeline.py     -> ExtractionResult JSON (`document` + shortlist)
```

The tree is the lossless record of the contract. The shortlist is built from the same tree, and its
`clause_id` values are node ids, so you can jump from a candidate to its place in `document`.

### 1. Loading (`src/contract_extractor/loaders/`)

**PDF** (`pdf_loader.py`, PyMuPDF). Text-layer PDFs only; a scanned PDF raises `No text layer found`
(no OCR). Per page:

- **Ruled tables** are found with `page.find_tables()` and returned as rows of cells. Text inside them is
  not emitted twice. A table that continues on the next page is joined, and a repeated header row is
  dropped.
- **Borderless tables**: each line is split into pieces at large horizontal gaps (tab stops, columns), and
  lines on the same baseline are merged into one row. Two or more consecutive multi-piece rows become an
  `aligned_text` table. A list marker or quoted term followed by a tab (`(a)  text`, `"Agent"  means`) is
  one line of text, not two cells.
- **Paragraphs** are split wherever a new item starts at the beginning of a line (`(a)`, `1.1`, `Clause 5`,
  `"Term" means`) after a line that ended a sentence or limb. So (a)/(b)/(c) never get glued together
  even when PyMuPDF puts them in one block.
- **Hyphens** at line ends are kept (`non-` + `payment` -> `non-payment`). Soft hyphens are removed.
- **Running headers/footers** (margin text repeating on half the pages or more) and **page numbers** are
  removed and listed in `document.coverage.removed`, so you can check what was taken out.
- **Footnotes** (small text at the bottom of a page starting with a marker) go to `document.footnotes`,
  linked to the node they appear under, instead of being mixed into clause text.
- **Contents pages** (a `CONTENTS` title followed by lines ending in page numbers, or any dot-leader line)
  are tagged so they are not parsed as headings.
- **Images**: pages with images or no text layer produce a warning naming the pages, since their text
  (a scanned schedule, a formula pasted as a picture) is not read.

**DOCX** (`word.py`, python-docx):

- **Automatic numbering is rendered.** In most agreements "7.2" and "(b)" are Word list numbers, not text,
  so `paragraph.text` doesn't contain them. The loader reads `numbering.xml` (levels, formats such as
  decimal / letter / roman, `%1.%2` templates, start values and overrides, numbering attached through
  styles) and puts the number back in front of the text.
- **Content controls** (`w:sdt`) are walked into, **tracked insertions**, hyperlinks and fields are
  included, and tracked deletions are not.
- **Tables** become one block with rows of cells. Merged cells are de-duplicated by cell identity, so two
  adjacent cells that both say `2.50%` are kept.
- **Indentation** (first-line start) is resolved from the paragraph, its numbering level or its style.
- **Footnotes and endnotes** are read from their parts. `TOC` styles mark contents lines.

`loaders/__init__.py` detects the file type from its magic bytes, not just the extension. A legacy `.doc`
is rejected with instructions to convert it to `.docx`.

### 2. Structure (`segmenter.py`, `toc.py`)

Headings, in order of precedence:

| Heading | Node kind | Notes |
|---|---|---|
| `SCHEDULE 2`, `APPENDIX A`, `ANNEX 1`, `EXHIBIT B` | `schedule` / `appendix` | Numbering restarts inside |
| `PART A`, `PART I` | `part` | Numbering restarts inside a schedule part |
| `ARTICLE IV`, `SECTION 1` | `article` / `section` | Groups of clauses |
| `1.`, `1.1`, `4.2.1`, `2.01`, `Clause 7`, `Section 4.2` | `clause` | Level from the numbering depth |
| Word heading style, or a short bold / larger / ALL CAPS line | `heading` | |

A numbered line is accepted as a heading only if it is **plausible**. That means the number follows the
previous one (4.3 -> 4.4, 4.3 -> 5, 4 -> 4.1) or the line looks like a heading (bold, larger, styled, ALL
CAPS, or a short title). Lines that look like sentences are rejected. That is why these stay body text:

- `10 Business Days after the due date ...`, `30 June 2030 is the Maturity Date`, `3 Month SOFR ...`
  (a number followed by a unit, month or noun)
- `Section 4.2 of this Agreement shall not apply`, `Clause 7.2 applies where ...`, `Part A of the
  Facility ...` (a reference followed by lower-case words)
- `2.50 per cent. per annum`

Body text inside a heading:

- **Sub-clauses** `(a)`, `(i)`, `(A)`, `(1)`, `a)` become child nodes, nested by marker type. `(i)` after
  `(h)` is the letter i, while `(i)` after `(a)` starts a roman list. `(v)`, `(x)` and `(ii)` are resolved
  the same way. Refs are built from the path, e.g. `6.3(b)(ii)`.
- **Definitions** (`"Margin" means ...`, `"Agent": ...`, `(a) "Base Rate" means ...`, and inside a
  definitions clause also unquoted `Business Day means ...`) become `definition` nodes. Their `(a)/(b)`
  items and a trailing proviso are their children, so a multi-line definition is never cut off at its
  first line.
- **Continuation paragraphs** attach to the sub-clause they belong to, using indentation. A paragraph
  back at the parent's indent (for example `provided that ...` after a list) becomes a `paragraph` node
  *after* the list, which keeps document order.
- A sentence that **runs over a page break** stays in the same node.
- **Tables** are attached to the node they appear in (`table_ids`) and rendered inline as
  `[Table t3]` plus ` | `-separated rows, so the node text reads correctly by itself.
- `5.1 Conversion Right. The Holder may...` gives number `5.1`, title `Conversion Right`, then the text.
  `ARTICLE IV` followed by a separate `REDEMPTION` line is merged into one heading.
- If a document has almost no structure (fewer than 3 headings), each paragraph becomes its own node.

### 3. Document analysis (`analysis.py`)

All rule-based, applied to every node:

| Output | What it captures |
|---|---|
| `definitions` | Every defined term with its **full** text (sub-items included), the node it is defined in, and `used_in` (every node using it). Also inline definitions such as `ABC PLC (the "Borrower")` |
| `cross_references` | `Clause 7.2(b)`, `Clauses 7.2 and 8.1`, `paragraph (a) above` (resolved relative to the clause it appears in), `paragraph 2 of Part A of Schedule 1`, `Schedule 3`. Each has `target_node_id`, or `external: true` for an Act, Code or other document |
| `quantities` | `percent` (2.50 per cent., 3%), `basis_points`, `ratio` (3.50:1, 3.50 to 1), `multiple` (3.0x), `amount` (USD 10,000,000, €5m), `date` (31 December 2030 -> ISO), `period` (5 Business Days, ten (10) days, 3 month). Each has a `value`, a `comparator` read from the wording in front of it (`shall not exceed` -> `<=`, `shall not be less than` -> `>=`, `in excess of` -> `>`, `greater than` -> `>`), and the surrounding `context`. Comparators never leak across table cells |
| `conditions` | `proviso` (provided that), `exception` (except, save that, other than, excluding), `condition` (if, unless, in the event that, upon the occurrence of, only if), `subject_to`, `override` (notwithstanding), `extent` (to the extent that), each with the text of its limb |
| `formulas` | Formula lines (`CR = (A x B) / C`) and the variables defined after them (`A is ...`, `B is ...`) |
| `topics` on each node | Provision type from the heading, inherited by everything under it: `interest`, `margin`, `benchmark`, `prepayment_cancellation`, `repayment`, `financial_covenants`, `general_undertakings`, `events_of_default`, `tax`, `increased_costs`, `fees`, `hedging`, `currency`, `conversion_equity`, `governing_law`, ... (see `TOPICS` in `analysis.py`) |
| `coverage` | Letters and digits in the loader output vs in the tree (`ratio` should be `1.0`), plus everything removed as a header, footer or page number. A ratio below 0.995 adds a warning |

### 4. Rule scoring (`taxonomy.yaml`, `taxonomy.py`)

`taxonomy.yaml` defines 12 embedded-derivative categories and 4 host-contract categories. Each has weighted
keywords (matched case-insensitively on word boundaries, tolerant of hyphen/space variants such as
`make-whole` / `make whole`) and regex patterns. A clause's score per category is
`sum(weight x min(count, 3))`, so one repeated word can't dominate. Clauses whose total
embedded-derivative score reaches `min_score` become **candidates**. Clauses that mostly match host
categories go to `host_context`. Definitions sections are skipped as candidates; their terms are
attached to the clauses that use them.

### 5. LLM classification (`llm.py`, `config.py`)

Only in `hybrid` mode.

- Uses the `openai` SDK's `AzureOpenAI` client, with settings from `config.py`. The deployment name is sent as the `model`.
- Candidates are sent in batches of 15 using `chat.completions.parse(...)` with a **pydantic schema**, so Azure returns schema-valid JSON (structured outputs, strict mode).
- The system prompt defines the IFRS 9 embedded-derivative concept and the category keys, and tells the model to identify and describe only, not to judge bifurcation. Clause text is passed as quoted data, with an instruction to ignore any instructions inside it.
- For each clause the model returns `is_relevant`, `categories`, `confidence` (0-1), a short `rationale` quoting the wording, and `extracted_terms` (underlying, strike/rate, trigger, exercise party, exercise period, currency).
- Results are validated: unknown category keys are dropped, confidence is clamped to 0-1, and verdicts for IDs that weren't sent are ignored.
- **Failures never lose data.** Auth errors, a wrong deployment name, rate limits, content-filter blocks, refusals and cut-off responses become entries in `warnings`. The affected clauses keep their rules-only result.
- Clauses the model rejects are moved to `rejected_by_llm` rather than deleted, so a reviewer can audit them.

### 6. Assembly (`pipeline.py`) and the API (`api.py`)

`extract()` runs the steps above and builds the `ExtractionResult`, in document order. `api.py` wraps it
in FastAPI. It checks the file type and size, streams the upload to a temporary folder (with the file
name sanitised), calls `extract()`, returns the result as JSON, and deletes the file. Document errors
become `400` responses with a readable `detail` message.

---

## Output format

### `document`: the complete contract

Excerpts from [`examples/sample_loan.pdf`](examples/sample_loan.pdf):

```jsonc
"document": {
  "root_ids": ["n1", "n2", "n3", "n14", ...],          // top-level nodes in order
  "nodes": [                                           // EVERY node, in document order
    {"id": "n34", "kind": "subclause", "number": "(b)", "ref": "6.3(b)", "title": null, "term": null,
     "text": "paragraph (a) above shall not apply if:",  // own text only; children hold the rest
     "level": 2, "parent_id": "n32", "children": ["n35", "n36"],
     "location": {"page_start": 3, "page_end": 3, "paragraph_start": null, "paragraph_end": null},
     "topics": ["prepayment_cancellation"], "table_ids": []}
  ],
  "tables": [
    {"id": "t1", "node_id": "n23", "source": "ruled", "n_rows": 4, "n_cols": 2,
     "rows": [["Leverage", "Margin (% p.a.)"],
              ["Greater than 3.00:1", "3.00 per cent."],
              ["Less than or equal to 3.00:1 but greater than 2.00:1", "2.50 per cent."],
              ["Less than or equal to 2.00:1", "2.00 per cent."]]}
  ],
  "definitions": [
    {"term": "Permitted Prepayment", "kind": "block", "node_id": "n8", "clause_id": "n4", "used_in": ["n31"],
     "text": "\"Permitted Prepayment\" means a prepayment:\n(a) made on the last day of an Interest Period; or\n(b) funded from the proceeds of an equity issue,\nprovided that no Default is continuing."}
  ],
  "cross_references": [
    {"source_node_id": "n32", "raw": "paragraph (b)", "target": "paragraph (b)", "target_node_id": "n34",
     "resolved": true, "external": false}
  ],
  "quantities": [
    {"node_id": "n38", "type": "ratio", "raw": "3.50:1", "value": 3.5, "unit": ":1", "comparator": "<=",
     "currency": null, "date": null,
     "context": "The Borrower shall ensure that Leverage in respect of any Relevant Period shall not exceed 3.50:1."}
  ],
  "conditions": [
    {"node_id": "n31", "type": "exception", "trigger": "except", "text": "except in the case of a Permitted Prepayment."}
  ],
  "formulas": [
    {"node_id": "n28", "text": "CR = (A x B) / C",
     "variables": [{"symbol": "A", "meaning": "the aggregate of the daily rates in the Interest Period;"},
                   {"symbol": "B", "meaning": "the number of days in the Interest Period; and"},
                   {"symbol": "C", "meaning": "360."}]}
  ],
  "footnotes": [{"node_id": "n46", "page": 4, "text": "1 Withholding tax rates are subject to ..."}],
  "coverage": {"blocks_total": 77, "blocks_assigned": 77, "input_chars": 3832, "output_chars": 3832, "ratio": 1.0,
               "removed": [{"page": 1, "text": "Facility Agreement - Execution Version", "reason": "running_header_footer"}]}
}
```

Reading it:

- **To get a clause with everything under it**, walk `children`, or in Python call
  `result.document.full_text(node_id)`. A node's `text` is only its own words, so nothing is stored twice.
- **`ref`** is the citation you would write: `6.3(b)(ii)`, `Schedule 1 > Part A > 2`. Definitions and
  unnumbered paragraphs have `ref: null`; use `term` / `parent_id`.
- **Node kinds:** `preamble`, `table_of_contents`, `schedule`, `appendix`, `part`, `article`, `section`,
  `clause`, `heading`, `subclause`, `definition`, `paragraph`.
- **`topics`** let a later stage find provisions by type, for example every node with `events_of_default`
  or `benchmark`, without keyword searching.
- Each **quantity, condition, cross-reference and formula** points to its node through `node_id` /
  `source_node_id`, so a threshold is never separated from the clause it comes from.

### The embedded-derivative shortlist

```jsonc
{
  "source": {"file": "note.pdf", "type": "pdf", "sha256": "...", "pages": 2, "paragraphs": null, "clause_count": 15},
  "mode": "hybrid",
  "model": "my-gpt4o-deployment",
  "warnings": [],
  "document": { /* above */ },
  "definitions": [ /* same list as document.definitions */ ],
  "host_context": [ /* clauses about principal, interest, maturity, currency */ ],
  "embedded_derivative_candidates": [
    {
      "clause_id": "n9", "number": "5.1", "title": "Conversion Right",   // clause_id = node id in document
      "text": "Each Noteholder has the right to convert ...",
      "location": {"page_start": 1, "page_end": 1, "paragraph_start": null, "paragraph_end": null},
      "score": 15.0,
      "keyword_hits": [{"category": "conversion_equity", "term": "right to convert", "count": 1, "weight": 3.0}],
      "rule_categories": ["conversion_equity"],
      "llm_assessment": {
        "is_relevant": true, "categories": ["conversion_equity"], "confidence": 0.95,
        "rationale": "Noteholder may convert Notes into Ordinary Shares at a fixed price.",
        "extracted_terms": {"underlying": "Ordinary Shares", "strike_or_rate": "USD 2.50", "trigger": null,
                            "exercise_party": "Noteholder", "exercise_period": "Issue Date to 10 Business Days before Maturity",
                            "currency": "USD", "other": null}
      },
      "related_definitions": [{"term": "Conversion Price", "text": "...", "clause_id": "n2", "node_id": "n3"}]
    }
  ],
  "rejected_by_llm": [ /* same shape: rule candidates the LLM judged not relevant */ ]
}
```

`llm_assessment` is `null` in `rules` mode, or for clauses whose LLM batch failed (see `warnings`).
Locations use `page_*` for PDFs and `paragraph_*` for DOCX. In the shortlist, a clause's `text` includes
its sub-clauses (but not child clauses: `5` and `5.1` are separate entries).

---

## Tuning

- **Add or change what is detected**: edit [`src/contract_extractor/taxonomy.yaml`](src/contract_extractor/taxonomy.yaml) (terms, weights, regex patterns, new categories). New embedded-derivative categories are picked up by the LLM prompt automatically.
- **More recall**: send a lower `min_score`, or `llm_sweep=true`.
- **Less noise**: send a higher `min_score`. The LLM stage already filters false positives into `rejected_by_llm`.
- Taxonomy edits apply after you **restart the server**.
- **Custom taxonomy at runtime**: `extract(path, taxonomy=load_taxonomy("my_taxonomy.yaml"))`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `Azure OpenAI is not configured (missing: ...)` in `warnings` | Fill in `.env` (see `.env.example`) and restart the server. Results are rules-only until you do |
| `authentication failed` | Wrong `AZURE_OPENAI_API_KEY` or `AZURE_OPENAI_ENDPOINT` |
| `deployment '...' not found` | `AZURE_OPENAI_DEPLOYMENT` must be the **deployment name**. Also check the region and `AZURE_OPENAI_API_VERSION` |
| `bad request: ... response_format` | The deployment's model or API version doesn't support structured outputs. Use gpt-4o 2024-08-06 or newer, and API version 2024-08-01-preview or newer |
| `bad request: ... reasoning_effort` / `temperature` | Leave `AZURE_OPENAI_REASONING_EFFORT` blank unless the deployment is a reasoning model |
| `response was cut off` | Send a smaller `batch_size` |
| `blocked by the Azure content filter` | The batch tripped Azure's filter. Those clauses keep rules-only results; adjust the filter policy in Azure if this is a false positive |
| `400 No text layer found` | Scanned PDF. OCR it first (e.g. `ocrmypdf in.pdf out.pdf`) |
| `400 password-protected` | Remove the PDF password and upload again |
| `413` | File too large. Raise `MAX_UPLOAD_MB` |
| Changes to `.env` or `taxonomy.yaml` have no effect | Restart the server |
| `legacy .doc file` | Convert to `.docx` first |

## Limitations

- Text-layer PDFs and `.docx` only. No OCR, and no legacy `.doc`. Text inside images (scanned schedules,
  formulas pasted as pictures) is not read; the pages are named in `warnings`.
- Structure detection is rule-based and tuned on LMA-style and US-style numbering. Unusual numbering, or
  two-column PDF layouts, may need segmenter tweaks. Run a few of your own agreements and check
  `coverage.ratio` and the tree before relying on it. Coverage proves no text was dropped, not that
  every heading was recognised.
- Borderless PDF tables are found from column gaps. A table whose cells wrap onto several lines may come
  out with extra rows. Ruled tables and all DOCX tables keep their exact cells.
- Quantities, conditions and formulas are pattern matches. They find the wording; they don't interpret
  it. For example, a margin grid gives each threshold and its comparator, but not which margin goes with
  which row. Use the table rows for that.
- Cross-references to clauses by title only ("the Prepayment clause") are not resolved. Numbered
  references are.
- Formulas written in prose ("the amount equal to A multiplied by B") are not detected as formulas.
  Their text is still in the node.
- DOCX: text boxes, headers/footers and comments are not read. Footnotes and endnotes are.
- Contract text is sent to your Azure OpenAI resource in hybrid mode. Send `mode=rules` for fully offline processing.
- Keyword rules are English-only.
- The LLM stage has been verified against the SDK's request/response formats through mocked HTTP, not against a live Azure deployment. Run one real contract through hybrid mode and review the output before relying on it.

## Project layout

```
pyproject.toml              dependencies
.env.example                the environment variables you need (copy to .env)
src/contract_extractor/
  config.py                 Azure settings from env / .env
  models.py                 pydantic data models (the output schema)
  loaders/                  pdf_loader.py (PDF + tables), word.py (DOCX + numbering), type detection
  toc.py                    table-of-contents detection
  segmenter.py              text blocks -> document tree (and the flat clause view)
  analysis.py               definitions, cross-references, quantities, conditions, formulas, topics, coverage
  taxonomy.yaml / .py       rule categories and scoring
  definitions.py            links defined terms to shortlisted clauses
  llm.py                    Azure OpenAI classifier
  pipeline.py               extract(): ties everything together
  api.py                    FastAPI app: POST /extract, GET /health
tests/                      pytest suite, with sample PDF/DOCX built at test time
  sample_contract.py        convertible note fixture
  sample_loan.py            LMA-style facility agreement fixture (tables, schedules, TOC, formulas, ...)
examples/                   sample_note.pdf / .docx, sample_loan.pdf / .docx
```
