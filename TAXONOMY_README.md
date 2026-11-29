# What is `taxonomy.yaml`?

`taxonomy.yaml` is the **list of things the tool looks for** in a contract.

Think of it as a checklist you hand to an assistant before they read a contract:

> "Highlight any clause that talks about converting into shares, paying back early, interest caps or floors,
> inflation-linked payments, foreign currency, and so on. Here are the words that usually signal each one."

The file is that checklist. The tool uses it to decide **which clauses are worth a closer look**.

File location: `src/contract_extractor/taxonomy.yaml`

---

## Why does it exist?

A contract can have hundreds of clauses, and only a few contain features that might be embedded derivatives
under IFRS 9. The tool needs a fast way to pick those few out. The taxonomy does that, before any AI is involved:

- It keeps the Azure OpenAI step small and cheap, because only likely clauses are sent to the model.
- It lets the tool work without Azure at all (`mode=rules`).
- Every flagged clause comes with the exact words that triggered it, so you can see why it was picked.

---

## What does it look like?

The file is a list of **categories**. Each category is one type of feature, with the words that signal it.

```yaml
issuer_call_prepayment:                      # the category's ID
  kind: embedded_derivative                  # what type of category it is
  label: Call / prepayment / early redemption option
  description: Issuer or borrower may repay or redeem before maturity, possibly at a premium.
  keywords:
    - {term: prepayment, weight: 2}
    - {term: make-whole, weight: 3}
    - {term: early redemption, weight: 3}
    - {term: redeem, weight: 1}
  patterns:
    - {term: "right to convert", pattern: "\\bright\\s+to\\s+convert\\b", weight: 3}
```

| Part | What it means |
|---|---|
| **category ID** | A short name for the feature type, such as `issuer_call_prepayment` |
| **kind** | `embedded_derivative` = a feature that might need separating. `host` = describes the main contract itself (amount, interest, maturity, currency) |
| **label / description** | Plain-English explanation. Azure is also given this, so it knows what the category means |
| **keywords** | Words or phrases to look for |
| **patterns** | Flexible wording matched by a rule, for cases where the exact words vary (an advanced option, and you can ignore it at first) |
| **weight** | How strong a signal the word is (1 = weak, 3 = strong) |

---

## How are the weights used?

Every time a keyword appears in a clause, the clause earns points equal to that keyword's weight:

- **Strong signal (3):** `make-whole`, `conversion price`, `knock-out`. These almost always mean a real feature.
- **Medium signal (2):** `prepayment`, `convertible`, `inflation`.
- **Weak signal (1):** `redeem`, `cap`, `ordinary shares`. These also appear in ordinary clauses, so they only help when they show up alongside other words.

A word counts at most 3 times per clause, so a clause can't win just by repeating one word.

The points are added up. If a clause reaches the **minimum score** (3 by default, set with the `min_score` field when you call the API),
it becomes a **candidate**. Anything below that is ignored.

### Example

> *"The Company may, at its option, redeem all of the Notes at any time after the second anniversary at their Principal Amount plus a make-whole premium."*

| Word found | Points |
|---|---|
| make-whole | 3 |
| redeem | 1 |
| **Total** | **4** |

4 is above the minimum of 3, so this clause is flagged as a **call / prepayment option**.

> *"Any notice under this Agreement shall be in writing."*

No checklist words appear, so the score is 0 and the clause is ignored.

---

## The two kinds of categories

**`embedded_derivative`** (12 of them). These are features that could be embedded derivatives:

| Category | What it catches |
|---|---|
| `conversion_equity` | Right to convert into shares |
| `issuer_call_prepayment` | Borrower or issuer can repay early, make-whole, redemption premium |
| `holder_put` | Lender or holder can demand early repayment |
| `term_extension` | Option to extend or roll over the maturity |
| `interest_cap_floor` | Caps, floors, "rate deemed to be zero if negative" |
| `leverage_stepup` | Step-ups, ratchets, interest multiplied by a factor |
| `index_inflation_linked` | CPI, RPI, other index-linked payments |
| `commodity_linked` | Payments tied to oil, gas, metals prices |
| `foreign_currency` | Payments in or converted to another currency |
| `credit_linked` | Payments tied to credit events or ratings |
| `contingent_trigger` | Barriers, knock-in/out, trigger events |
| `price_adjustment` | Rents or prices that adjust with an index or sales |

**`host`** (4 of them). These describe the main contract: principal amount, interest and payment terms,
maturity, and the contract's currency. They aren't derivatives. They are kept as background because the
next step (deciding whether a feature is "closely related" to its host contract) needs them. They come
out in the `host_context` section of the results.

---

## What happens when you edit it?

Editing the file changes **what the tool notices**. You don't change any code. Restart the API server
and the change applies to every upload after that.

| You want to... | Edit... |
|---|---|
| Catch a phrase the tool missed | Add the phrase as a keyword under the right category |
| Stop false alarms from a common word | Lower its weight, or delete it |
| Make a phrase count for more | Raise its weight |
| Track a new type of feature | Add a whole new category with `kind: embedded_derivative` |

### Worked example

A contract says: *"The Borrower may buy back the loan early by paying a termination charge of 2%."*

The tool misses it, because "termination charge" isn't on the checklist. To fix that, open the file,
find `issuer_call_prepayment`, and add one line under `keywords`:

```yaml
    - {term: termination charge, weight: 3}
```

Restart the server, upload the contract again, and that clause is now flagged as a prepayment option.

---

## What it does *not* do

- **It doesn't understand meaning.** It only matches words. A clause using wording that isn't on the list will be missed, and a clause that happens to use a listed word can be flagged by mistake.
- **It doesn't make the final call.** In hybrid mode, Azure OpenAI reviews each flagged clause and can reject false alarms (they go in `rejected_by_llm`). The decision on whether bifurcation is required is made later, in a separate step.
- **It can't rescue what it never flagged.** A clause that scores below the minimum never reaches Azure. This is why the checklist needs to be tested on your real contracts: read the clauses that were *not* flagged and add any missing wording.

---

## Editing tips

1. **Keep the indentation exactly as it is.** YAML is sensitive to spaces. Copy an existing line and change the words.
2. **Use weight 3 for phrases, weight 1 for single common words.** `conversion price` is specific. `price` alone is not.
3. **Restart the API server after every change**, then test. The server reads the file once and keeps it in memory, so
   edits don't apply to a server that is already running. Rules mode is free and needs no Azure account:
   ```bash
   curl -X POST http://localhost:8000/extract -F "file=@your_contract.pdf" -F mode=rules
   ```
   Compare the list of flagged clauses (`embedded_derivative_candidates`) before and after your edit.
4. **If the tool stops with an error after an edit**, the YAML is usually malformed (a missing colon, bad indentation) or a pattern has a typo. Undo the last change and try again.
5. **Run the tests after larger changes** with `pytest`. A few tests check that specific wording is detected, so a failure means an edit changed something you may not have intended.

---

## In one sentence

`taxonomy.yaml` is the tool's editable checklist of contract features and the words that signal them,
and changing it changes which clauses the tool picks out for review.
