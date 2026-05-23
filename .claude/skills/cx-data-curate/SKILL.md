---
name: cx-data-curate
description: Curate raw CX data (under data/cx-data/raw/) into pre-computed analytics rollups at data/cx-data/curated/{type}/{yearMonth}.{md,json}. Use after cx-data-load to enable instant sentiment / pain-point / topic queries without rescanning raw. Accepts a JSON array of {type, yearMonth} requests.
---

# Skill: cx-data-curate

## Purpose

Curation is **compute-once, query-forever**. Each curate run reads raw JSON, computes analytics, and writes a compact rollup. Downstream questions about sentiment, pain points, satisfaction, popular topics, or business terms read the rollup — they do not rescan raw.

Curated output is **NOT** a per-record dump. It is an aggregated analytics report.

## Prerequisites

- `cx-data-load` skill must have been run first so raw data exists.
- Raw JSON file present at `data/cx-data/raw/{type}/{yearMonth}/data.json`.

## Inputs

JSON array of curation requests:

```json
[
  {"type": "email", "yearMonth": "2026-01"},
  {"type": "phone-call-transcripts", "yearMonth": "2026-02"}
]
```

- `type` ∈ `email`, `phone-calls-notes`, `member-notes`, `phone-call-transcripts`
- `yearMonth` format: `yyyy-mm`

## Step 1: Read raw data

For each request, read `data/cx-data/raw/{type}/{yearMonth}/data.json`.

- If the file is missing → skip and report under `errors`.
- If the JSON array is empty `[]` → write blank `.md` and blank `.json` (see Step 5). Report `recordCount: 0` and continue.

## Step 2: Per-record extraction

For each raw record, derive:

| Field | How to extract |
|-------|----------------|
| `id` | Record GUID (entity-dependent: `activityid`, `annotationid`, etc.) |
| `timestamp` | Created-on or activity start (ISO 8601) |
| `text` | Type-specific text body (see below) |
| `sentiment` | `Positive` / `Neutral` / `Negative` / `Mixed` — from existing sentiment tagging or recompute on `text` |
| `topics` | Set of canonical topic tags matched against `text` (see Topic taxonomy) |
| `entities` | Named people/orgs mentioned (best-effort extraction) |

**Type-specific text source**:
- `email` → subject + description
- `phone-calls-notes` → subject + description + direction
- `member-notes` → subject + notetext
- `phone-call-transcripts` → concatenated speaker turns (already grouped)

**Noise stripping before topic/term analysis**:
- Greetings/sign-offs: "Hi", "Hello", "Have a good day", "Thanks for calling"
- IVR & call boilerplate: "This call may be recorded", "Press 1 for...", "Welcome to..."
- Filler & pure-number turns (e.g., `"0 0 0"`, `"3 6 8 1"`)
- Single-word affirmations alone on a turn ("OK", "yes", "hello")

Keep: business content, complaints, concerns, resolutions, action items, technical details.

## Step 3: Topic taxonomy

Use this canonical set when tagging `topics`. Match case-insensitively on keyword presence.

| Topic | Trigger keywords (non-exhaustive) |
|-------|-----------------------------------|
| Password / Access | password, login, locked out, reset, MFA, 2FA, authenticator |
| Errors / Problems | error, broken, doesn't work, failed, issue, problem, bug |
| System Issues | down, outage, slow, crash, freeze, lag, app issue, system |
| Fees & Costs | fee, charge, cost, refund of fee, price, expensive |
| Cancellations | cancel, close account, terminate, stop service |
| Fraud / Security | fraud, scam, unauthorized, suspicious, phishing, stolen |
| Wait Times / Delays | wait, hold, delay, slow response, queue, long time |
| Customer Frustration | frustrated, angry, upset, unhappy, annoyed, ridiculous |
| Disputes / Refunds | dispute, refund, chargeback, reimbursement |
| Transfer / Payment Failures | transfer failed, payment declined, etransfer error |
| Card / PIN | card, debit, credit, PIN, tap, chip |
| Mobile / App | app, mobile, iOS, Android, update version |
| Online Banking | online banking, web, browser, portal |
| Loans / Mortgage | loan, mortgage, LOC, line of credit, rate |
| Deposits / Transfers | deposit, transfer, etransfer, interac, wire |
| Statements / Records | statement, history, transaction list, record |

Topics are **multi-label** — a record can have any number of topic tags.

## Step 4: Aggregate analytics

Compute the following over all records in the month:

### 4a. Overall counts
- `totalRecords`
- `sentimentBreakdown` — `{Positive, Neutral, Negative, Mixed}` counts and percentages

### 4b. Top topics overall
- Top 15 topics by record-count, with mention counts.

### 4c. Top topics BY sentiment (KEY ANALYTICAL OUTPUT)
For each sentiment bucket (`Negative`, `Positive`, `Mixed`, `Neutral`), compute:
- Top 10 topics by record-count within that bucket
- Each row: `topic`, `countInBucket`, `pctOfBucket`, `liftVsOverall` (= `pctOfBucket / pctOverall` — values > 1 mean the topic over-indexes for that sentiment)

This is what answers "what are clients complaining about" (Negative top topics) and "what are clients happy about" (Positive top topics).

### 4d. Top business terms
After stripping the noise listed in Step 2 and removing English stop-words:
- Top 30 unigrams
- Top 20 bigrams
- Top 10 trigrams

Provide counts. Optionally provide a per-sentiment top-10 unigram list if it adds signal (skip if too noisy).

### 4e. Representative samples
For each sentiment bucket, pick **3-5 short excerpts** (<= 280 chars each) that are illustrative. Prefer ones containing one of the top topics for that bucket. Include `id`, `timestamp`, and the excerpt.

### 4f. Drill-down index
For each topic in §4b (top 15 overall), list **up to 50 record IDs** (no text — just IDs) per sentiment bucket. This lets a follow-up query go back to raw for the specific calls of interest without scanning everything.

## Step 5: Write outputs

Write **two files**:

### 5a. `data/cx-data/curated/{type}/{yearMonth}.json`

The structured rollup — this is what programmatic queries should read.

```json
{
  "type": "phone-call-transcripts",
  "yearMonth": "2026-04",
  "source": "data/cx-data/raw/phone-call-transcripts/2026-04/data.json",
  "curatedAt": "2026-05-22T...Z",
  "totalRecords": 32277,
  "sentimentBreakdown": {
    "Positive": {"count": 18552, "pct": 57.5},
    "Neutral":  {"count": 13598, "pct": 42.1},
    "Negative": {"count": 61,    "pct": 0.19},
    "Mixed":    {"count": 66,    "pct": 0.20}
  },
  "topTopicsOverall": [
    {"topic": "Password / Access", "count": 22458}
  ],
  "topTopicsBySentiment": {
    "Negative": [
      {"topic": "Customer Frustration", "count": 38, "pctOfBucket": 62.3, "liftVsOverall": 18.7}
    ],
    "Positive": [],
    "Mixed":    [],
    "Neutral":  []
  },
  "topTerms": {
    "unigrams": [{"term": "card", "count": 4821}],
    "bigrams":  [{"term": "password reset", "count": 612}],
    "trigrams": [{"term": "online banking app", "count": 88}]
  },
  "samples": {
    "Negative": [{"id": "...", "timestamp": "...", "excerpt": "..."}],
    "Positive": [],
    "Mixed":    [],
    "Neutral":  []
  },
  "drilldownIndex": {
    "Password / Access": {
      "Negative": ["id1","id2"],
      "Positive": ["..."]
    }
  }
}
```

### 5b. `data/cx-data/curated/{type}/{yearMonth}.md`

Human-readable view of the same data. Skeleton:

```markdown
# {type} — {yearMonth}

**Source**: data/cx-data/raw/{type}/{yearMonth}/data.json
**Total records**: {n}
**Curated at**: {iso-timestamp}

## Sentiment breakdown
| Sentiment | Count | % |
|-----------|-------|---|
| Positive  | ... | ...% |
| Neutral   | ... | ...% |
| Negative  | ... | ...% |
| Mixed     | ... | ...% |

## Top topics overall
| # | Topic | Count |
|---|-------|-------|
| 1 | ... | ... |

## Pain points — top topics in Negative calls
| # | Topic | Count | % of Negative | Lift vs overall |
|---|-------|-------|---------------|-----------------|
| 1 | ... | ... | ...% | ...x |

## What's working — top topics in Positive calls
| # | Topic | Count | % of Positive | Lift vs overall |
|---|-------|-------|---------------|-----------------|
| 1 | ... | ... | ...% | ...x |

## Top topics in Mixed calls
...

## Top topics in Neutral calls
...

## Top business terms
### Unigrams (top 30)
| Term | Count |
|------|-------|
...

### Bigrams (top 20)
...

### Trigrams (top 10)
...

## Representative excerpts
### Negative samples
- `{id}` ({timestamp}) — "{excerpt}"

### Positive samples
...

### Mixed samples
...

### Neutral samples
...

## Drill-down index
_For each top topic, IDs of up to 50 records per sentiment bucket. Use these to fetch raw transcripts when needed._

### Password / Access
- Negative: `id1`, `id2`, ...
- Positive: ...
...
```

### Empty-data files

If raw is `[]`, both files still get written. The `.json` has zero counts and empty arrays. The `.md` says:

```markdown
# {type} — {yearMonth}
No data available for this period.
_Curated at: {iso-timestamp}_
```

## Step 6: Report results

Return JSON:

```json
{
  "curated": [
    {"type": "phone-call-transcripts", "yearMonth": "2026-04", "recordCount": 32277,
     "mdFile": "data/cx-data/curated/phone-call-transcripts/2026-04.md",
     "jsonFile": "data/cx-data/curated/phone-call-transcripts/2026-04.json"}
  ],
  "errors": []
}
```

## Notes

- The curated `.json` is the **machine-readable source of truth** for downstream queries. The `.md` is the human view.
- There is no `latest-curate-time.json`. Each curation is scoped to specific type+month pairs.
- A blank file is always written even when raw is empty, so downstream queries can distinguish "no data" from "not yet curated".
- The drill-down index makes raw rescans cheap when needed — fetch only the specific call IDs the question requires.
- Curation is deterministic: re-running on the same raw should produce the same rollup. Safe to re-run.
