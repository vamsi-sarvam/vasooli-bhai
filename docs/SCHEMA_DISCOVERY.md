# Schema discovery (production Metabase) — 2026-05-18

Captured via `mcp__metabase-sarvam__*` against `metabase.sarvam.ai`.
Source of truth for Vasooli + Rocket configuration.

## Databases visible to the bot's API key

| Metabase database_id | Engine | Schema | Notes |
|---|---|---|---|
| **6** | postgres | `public` | Has the `campaigns` table — platform campaign config |
| **9** | clickhouse | `sarvam-app-analytics-db` | First ClickHouse instance |
| **10** | postgres | `public` | **`agent-evals`** — post-call eval results, ASR/TTS test results |
| **13** | clickhouse | `sarvam-app-analytics-db` | **Prod ClickHouse read replica** — `samvaadclickhousereadreplica`. Use this. |

Pin in `.env.vasooli`:
```
METABASE_SCOPE_DATABASE_IDS=10,13
```

## EngagementFacts (table_id 229 in db 13)

The fact table for every Samvaad voice/chat interaction. 61 columns.

### Hot path columns (Vasooli + Rocket use these)

| field_id | Name | Type | Notes |
|---|---|---|---|
| `t229-2` | **org_id** | `LowCardinality(String)` PK | Primary scope filter — lender or sales-customer domain |
| `t229-6` | campaign_id | String PK | Structured (lender-prefix + segment + date), e.g. `Idfc-17-18--07c21a4e-da30` |
| `t229-8` | interaction_id | String PK | One row = one bot ↔ user interaction |
| `t229-12` | v2v_connectivity_status | LowCardinality | Voice-to-voice connect status |
| `t229-13` | chat_connectivity_status | LowCardinality | Chat connect status |
| `t229-14` | **completion_status** | LowCardinality | `completed`, `failed`, `partial`, `pending`, `rescheduled`, `UNKNOWN` |
| `t229-15` | next_action_status | LowCardinality |  |
| `t229-20` | start_datetime | DateTime **Nullable** | **DO NOT USE for date filters — 25.4% NULL rows** |
| `t229-22` | **effective_datetime** | DateTime NOT NULL | **Use this for all date filters** |
| `t229-23` | **bot_contact_identifier** | String | Bot's outbound phone number |
| `t229-25` | user_contact_hashed | String | User phone (hashed; safe to join on) |
| `t229-29` | num_messages | UInt32 | Conversation length |
| `t229-30` | **initial_agent_variables** | JSON String | Call inputs |
| `t229-31` | **final_agent_variables** | JSON String | **All disposition + KPI fields live here** |
| `t229-35` | on_end_agent_variables | Map<String,String> | **Empty for most lenders — don't rely on it** |
| `t229-38` | channel_type | LowCardinality |  |
| `t229-39` | **channel_direction** | LowCardinality | `inbound`, `outbound`, `UNKNOWN` |
| `t229-43` | retry_attempt | UInt8 |  |
| `t229-45` | failure_reason | LowCardinality | Mostly dialer-side: "API key is required", "Bot phone number not found for X", "Attempts per min exceeded" |
| `t229-46` | end_reason | LowCardinality | `AGENT_ENDS`, `USER_ENDS`, `NO_END_REASON` |
| `t229-54` | audio_duration | Float32 | AHT proxy |
| `t229-55` | final_duration | Float32 | Trimmed duration |
| `t229-59` | llm_model_name | String |  |

### `final_agent_variables` JSON structure

Top-level keys (every lender):
```
{
  "agent_variables": { ...lender-specific fields including disposition },
  "internal_variables": { "campaign_id", "bot_phone_number", "channel_type", "job_id", "interaction_id" },
  "system_variables": { "output_language", "output_language_name", "start_datetime", "asr_prompt", "interaction_start_time", "interaction_end_time" }
}
```

### Disposition shape varies per lender — TWO PATTERNS observed

#### Pattern A — IDFC, Mahindra (single string disposition)

`agent_variables.disposition` is a single string:
- `promise_to_pay`
- `refused_to_pay`
- `other`

Mirrored by boolean flags:
- `agent_variables.promised_to_pay` ∈ {"True", "False"}
- `agent_variables.refused_to_pay` ∈ {"True", "False"}

Other agent_variables keys observed for IDFC:
`lender_name`, `user_name`, `product_type` (Two Wheeler Loan / Consumer Durable Loan / personal),
`loan_number`, `EMI_amount`, `days_due`, `late_charge`, `Penal_charges`, `Bounce_charges`,
`mandate_bank`, `payment_link`, `late_reason`, `dispute_reason`, `refused_to_pay_reason`,
`is_dispute`, `user_busy`, `key_delivered`, `bot_went_loop`, `is_deceased`, `is_wrong_number`,
`partial_payment`, `payment_failure`, `is_call_forwarding`, `is_fraudulent_loan`,
`is_on_call_payment`, `already_paid`, `ai_effectiveness`, `call_effectiveness`, `summary`,
`camp_segment`, `harsher_bot`, `connected_call_count`, `optimal_disposition`, `optimal_ptp_datetime`

#### Pattern B — Axis (N boolean flags + final_disposition composite)

No single `disposition` key. Instead:
- `agent_variables.final_disposition` — composite string, mostly `"na"` until populated
- `agent_variables.disposition_ptp` ∈ {"true", "false"}
- `agent_variables.disposition_rtp` ∈ {"true", "false"}
- `agent_variables.disposition_fptp` (full PTP)
- `agent_variables.disposition_callback`
- `agent_variables.disposition_settlement`
- `agent_variables.disposition_partialpayment`
- `agent_variables.disposition_dispute`
- `agent_variables.disposition_escalation`
- `agent_variables.disposition_alternatenumber`
- `agent_variables.disposition_alreadypaidclaim`

Plus DPD fields:
- `agent_variables.last_cr_dpd` (integer, days past due)
- `agent_variables.due_date` (e.g. "05-01-2026")
- `agent_variables.cutoff_date` (campaign cutoff)
- `agent_variables.balance_outstanding`, `final_overdue`, `sanction_limit`

### Mandatory filters on every EngagementFacts query

Always include these three WHERE conditions (in addition to org_id):
```sql
WHERE org_id = '<lender>'
  AND effective_datetime >= <date_start>   -- NOT start_datetime (25.4% NULL)
  AND is_debug_call = 0                    -- exclude internal test calls
  AND is_deleted = 0                       -- exclude soft-deleted rows
```

Timezone: data is stored in UTC. For IST grouping:
```sql
toStartOfDay(toTimeZone(effective_datetime, 'Asia/Kolkata')) AS day
```

### ClickHouse JSON extraction syntax for Vasooli

For Pattern A (IDFC-style):
```sql
SELECT
  org_id,
  JSONExtractString(final_agent_variables, 'agent_variables', 'disposition') AS disposition,
  JSONExtractString(final_agent_variables, 'agent_variables', 'lender_name') AS lender_name,
  JSONExtractString(final_agent_variables, 'agent_variables', 'product_type') AS product_type,
  toInt32OrZero(JSONExtractString(final_agent_variables, 'agent_variables', 'days_due')) AS dpd_days,
  count() AS calls
FROM `sarvam-app-analytics-db`.EngagementFacts
WHERE org_id = 'idfc.com'
  AND effective_datetime >= now() - INTERVAL 7 DAY
  AND is_debug_call = 0
  AND is_deleted = 0
  AND completion_status = 'completed'
GROUP BY org_id, disposition, lender_name, product_type, dpd_days
```

For Pattern B (Axis-style):
```sql
SELECT
  org_id,
  multiIf(
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_ptp') = 'true', 'PTP',
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_rtp') = 'true', 'RTP',
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_callback') = 'true', 'CB',
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_settlement') = 'true', 'SETTLED',
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_partialpayment') = 'true', 'PARTIAL',
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_dispute') = 'true', 'DISPUTE',
    JSONExtractString(final_agent_variables, 'agent_variables', 'disposition_alreadypaidclaim') = 'true', 'ALREADY_PAID',
    'OTHER'
  ) AS disposition,
  count() AS calls
FROM `sarvam-app-analytics-db`.EngagementFacts
WHERE org_id = 'axisbank.com'
  AND effective_datetime >= now() - INTERVAL 7 DAY
  AND is_debug_call = 0
  AND is_deleted = 0
  AND completion_status = 'completed'
GROUP BY org_id, disposition
```

## Production org_id catalogue (sampled 2026-05-18)

Top 40 by total interaction count.

### Collections (Vasooli's scope)

| org_id | Lender | Interactions |
|---|---|---|
| `tatacapital-outbound.com` | Tata Capital (outbound) | 311M |
| `idfc.com` | IDFC First Bank | 203M |
| `sbilife.co.in` | SBI Life | 119M |
| `credresolve.com` | Cred Resolve | 111M |
| `sarvam-load-testing.ai` | (internal — exclude) | 30M |
| `cred.club` | Cred | 26M |
| `sbilife-sep.co.in` | SBI Life (SEP variant) | 24M |
| `mahindrafinance.com` | Mahindra Finance | 24M |
| `kamakhya.org.in` | Kamakhya (microfinance) | 21M |
| `axisbank.com` | Axis Bank | 20M |
| `licindia.com` | LIC | 14M |
| `ipac.com` | ipac (collections vendor?) | 13M |
| `tatacapital-housing.com` | Tata Capital Housing | 8M |
| `tatacapital-welcomecall.com` | Tata Capital (welcome) | 7M |
| `tata-capital-hybrid.com` | Tata Capital (hybrid) | 7M |
| `neowise.money` | Neowise | 6M |
| `repaio.com` | Repaio | 1M |
| `kamkhya2.org.in` | Kamakhya 2 | 1M |
| `TCHFL-welcomecall.com` | TCHFL welcome | 952k |
| `TCHFL-collections.com` | TCHFL collections | 719k |
| `chola.com` | Cholamandalam | 587k |

### Sales (Rocket's scope) — confirmed in production ✓

| org_id | Customer | Interactions |
|---|---|---|
| `idfcsales.com` | IDFC Sales | 55M |
| `justdial.com` | JustDial | 1.7M |
| `urbancompany.com` | Urban Company | 3.4M |
| `indiamart.com` | IndiaMART | 786k |
| `carrum.com` | Carrum | 537k |
| `fi.money` | Fi.money | 675k |
| `lendahandindia.org` | LendaHand | 486k |

### Out of scope (neither agent)

| org_id | Notes |
|---|---|
| `sarvam-load-testing.ai` / `sarvamai` / `moa.ai` | Internal load testing |
| `nha.in`, `up.gov`, `maharashtra.in`, `sebi.gov.in`, `karnataka.gov.in`, `depwd.in`, `gurugram.com`, `maharashtrastcb-nabard.com` | Government / service |
| `edgegrid.com` | Unknown |

## Workflow tables (db 13 — same ClickHouse as EngagementFacts)

These track pipeline execution events (not user interactions). Date filter column is **`event_timestamp`**, not `effective_datetime`.

| Table | Purpose | Date column |
|---|---|---|
| `WorkflowRunEvents` | Per-run lifecycle events (started, completed, failed) | `event_timestamp` DateTime64(3,'UTC') NOT NULL |
| `WorkflowNodeEvents` | Per-node execution within a run | `event_timestamp` DateTime64(3,'UTC') NOT NULL |
| `WorkflowRunEventsRaw` | Raw unprocessed events | `event_timestamp` DateTime64(3,'UTC') NOT NULL |

Template:
```sql
SELECT
  toStartOfDay(toTimeZone(event_timestamp, 'Asia/Kolkata')) AS day,
  count() AS events
FROM `sarvam-app-analytics-db`.WorkflowRunEvents
WHERE event_timestamp >= now() - INTERVAL 7 DAY
GROUP BY day
ORDER BY day
```

## agent-evals (Postgres database_id=10) — surface area

| Table | Purpose | Date column |
|---|---|---|
| `post_call_eval_job` (126) | Job records for eval runs | `interaction_date` varchar YYYYMMDD |
| `post_call_eval_results` (127) | Pass/fail + scores per interaction | **no direct date column** — join to `post_call_eval_job` |
| `post_call_eval_details_unified` (118) | Joined detail view | double-join needed for date |
| `asr_post_call_results` (137) | ASR (speech recognition) accuracy results | `interaction_date` varchar YYYYMMDD |
| `tts_post_call_results` (136) | TTS (speech synthesis) quality results | `interaction_date` varchar YYYYMMDD |
| (Plus `_archive` variants) | Historical | same pattern |

### Date filter pattern for agent-evals

Tables with `interaction_date` (job, asr, tts):
```sql
WHERE interaction_date = '20260518'      -- exact day
-- or
WHERE interaction_date >= '20260511' AND interaction_date <= '20260518'
```

For `post_call_eval_results` (no date column), join to `post_call_eval_job`:
```sql
SELECT r.*, j.interaction_date
FROM post_call_eval_results r
JOIN post_call_eval_job j ON r.job_id = j.id
WHERE j.interaction_date >= '20260511'
```

**Note:** The `interaction_id` in agent-evals does NOT contain a date prefix. Do not attempt to extract dates from it.

## Recommended Vasooli + Rocket scope updates

### `.env.vasooli`
```
METABASE_DEFAULT_COLLECTION_ID=418
METABASE_SCOPE_WRITE_COLLECTIONS=418
METABASE_SCOPE_DATABASE_IDS=10,13
```

### KPI library seed (Vasooli — `seed_collections`)
Replace placeholder lender list with the real `org_id` → canonical mapping above.

### KPI library seed (Rocket — `seed_sales`)
Add the confirmed sales orgs (idfcsales, indiamart, justdial) + extensions (urbancompany, fi.money, carrum, lendahandindia).

### Vasooli prompt additions
1. Disposition lives in `final_agent_variables` JSON, not a column.
2. Per-lender variability — IDFC pattern vs Axis pattern.
3. ClickHouse `JSONExtractString` syntax (not Postgres `->>` notation).
4. `org_id` is the primary partition key — every query must filter on it first.
5. `completion_status = 'completed'` filter excludes failed dialer attempts.
6. `on_end_agent_variables` Map is unreliable (empty for most orgs) — use `final_agent_variables` instead.
7. **Always use `effective_datetime` for date filters on EngagementFacts** — `start_datetime` is Nullable with 25.4% NULL rows.
8. **Always add `is_debug_call = 0` and `is_deleted = 0`** to exclude test and soft-deleted rows.
9. **Workflow tables use `event_timestamp`** — different column from EngagementFacts.
10. **agent-evals date column is `interaction_date` (varchar YYYYMMDD)** — not extractable from `interaction_id`. `post_call_eval_results` has no date column; must join to `post_call_eval_job`.
11. **Org isolation**: never mix schemas across lenders. Axis CC PDM ≠ IDFC PL predue. Urban Company is sales scope (not collections).
