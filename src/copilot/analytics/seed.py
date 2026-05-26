"""Bootstrap seed data for the KPI library.

Two seeds:

  - `seed_collections()` for Vasooli Bhai — lender partners, loan products,
    disposition codes, collections KPIs.
  - `seed_sales()` for Rocket Singh — Samvaad B2B sales orgs, sales KPIs.

The library is in-memory and is overwritten by `memory_save_kpi` calls
during normal operation, so anything the team teaches the bot at runtime
takes precedence over the seed.

Sources:
  - Sarvam Samvaad collections business (IDFC/Axis/Mahindra/Chola/Tata work).
  - Common credit-collections industry terms (DPD buckets, RPC, predue/postdue).
  - Sarvam Samvaad sales (idfcsales / indiamart / justdial customer orgs).
"""

from __future__ import annotations

from copilot.analytics.kpi_library import (
    DispositionVocabulary,
    KPIDefinition,
    KPILibrary,
    ProductMapping,
)


# ══════════════════════════════════════════════════════════════════════
# COLLECTIONS — Vasooli Bhai's seed
# ══════════════════════════════════════════════════════════════════════


# Lenders observed in EngagementFacts (production samples, 2026-05-18).
# Canonical name maps to ALL real org_id variants — Vasooli must filter by these
# exact strings (the org_id column uses these as primary key).
_COLLECTIONS_LENDERS: list[ProductMapping] = [
    ProductMapping(
        canonical="IDFC First Bank",
        aliases=["IDFC", "IDFC FIRST", "idfc_first", "idfc.com"],
    ),
    ProductMapping(
        canonical="Axis Bank",
        aliases=["Axis", "AXIS", "axisbank.com"],
    ),
    ProductMapping(
        canonical="Mahindra Finance",
        aliases=["Mahindra", "MMFSL", "mahindra_finance", "mahindrafinance.com"],
    ),
    ProductMapping(
        canonical="Cholamandalam",
        aliases=["Chola", "CHOLA", "Cholamandalam Finance", "chola.com"],
    ),
    ProductMapping(
        canonical="Tata Capital",
        aliases=[
            "Tata",
            "TATA",
            "tatacapital-outbound.com",
            "tatacapital-housing.com",
            "tatacapital-welcomecall.com",
            "tata-capital-hybrid.com",
            "TCHFL-collections.com",
            "TCHFL-housing.com",
            "TCHFL-welcomecall.com",
        ],
    ),
    ProductMapping(
        canonical="SBI Life",
        aliases=["SBI Life Insurance", "sbilife.co.in", "sbilife-sep.co.in"],
    ),
    ProductMapping(
        canonical="LIC",
        aliases=["Life Insurance Corp", "LIC of India", "licindia.com"],
    ),
    ProductMapping(
        canonical="Cred",
        aliases=["CRED", "cred.club"],
    ),
    ProductMapping(
        canonical="Cred Resolve",
        aliases=["credresolve.com"],
    ),
    ProductMapping(
        canonical="Kamakhya Microfinance",
        aliases=["Kamakhya", "kamakhya.org.in", "kamkhya2.org.in"],
    ),
    ProductMapping(
        canonical="IPAC",
        aliases=["ipac.com"],
    ),
    ProductMapping(
        canonical="Neowise",
        aliases=["neowise.money"],
    ),
    ProductMapping(
        canonical="Repaio",
        aliases=["repaio.com"],
    ),
    ProductMapping(
        canonical="HDFC Life",
        aliases=["HDFC LIFE", "HDFCLIFE", "hdfclife.com"],
    ),
    ProductMapping(
        canonical="Bharati AXA",
        aliases=["BHARATIAXA", "Bharti AXA", "bharati-axa.com"],
    ),
    ProductMapping(
        canonical="DPD Zero",
        aliases=["dpdzero.com", "dpdzero", "DPDZero", "DPD Zero", "dpd zero"],
    ),
]

_LOAN_PRODUCTS: list[ProductMapping] = [
    ProductMapping(canonical="Personal Loan", aliases=["PL", "personal_loan", "personalloan"]),
    ProductMapping(canonical="Home Loan", aliases=["HL", "home_loan"]),
    ProductMapping(canonical="Auto Loan", aliases=["AL", "Vehicle Loan", "VL", "auto_loan"]),
    ProductMapping(canonical="Credit Card", aliases=["CC", "credit_card"]),
    ProductMapping(canonical="Business Loan", aliases=["BL", "business_loan", "MSME Loan"]),
    ProductMapping(canonical="Two-Wheeler Loan", aliases=["TW", "2W Loan", "twowheeler"]),
    ProductMapping(canonical="Loan Against Property", aliases=["LAP", "loan_against_property"]),
]

_COLLECTIONS_DISPOSITIONS = DispositionVocabulary(
    product="default",
    code_to_meaning={
        "PTP": "Promise to Pay — borrower agreed a payment date",
        "RTP": "Refused to Pay",
        "BTP": "Broken Promise — earlier PTP not honoured",
        "CB": "Call Back — borrower asked to be called later",
        "RPC": "Right Party Contact — reached the borrower themselves",
        "WPC": "Wrong Party Contact — reached someone else",
        "BUSY": "Number busy",
        "NA": "Not Answered / No Answer",
        "SW": "Switched Off",
        "RNR": "Ringing No Response",
        "NR": "Not Reachable",
        "INV": "Invalid Number",
        "DEC": "Deceased",
        "DIS": "Disputed",
        "ALR": "Already Paid",
        "WN": "Wrong Number",
        "LANG": "Language Barrier",
        "REQ_CB": "Requested Callback",
    },
)

_COLLECTIONS_KPIS: list[KPIDefinition] = [
    KPIDefinition(
        name="Connectivity Rate",
        definition=(
            "Share of dialled contacts that connected to a human voice "
            "(any RPC or WPC). Typically: connected_calls / total_dialled."
        ),
        aliases=["connectivity", "connect rate", "contact rate"],
        tags=["collections", "operational"],
    ),
    KPIDefinition(
        name="RPC Rate",
        definition=(
            "Right Party Contact rate — share of contacts that reached the "
            "actual borrower (not a third party). Typically rpc / connected_calls."
        ),
        aliases=["rpc", "right party contact"],
        tags=["collections", "operational"],
    ),
    KPIDefinition(
        name="PTP Rate",
        definition=(
            "Share of RPC contacts that resulted in a Promise To Pay. "
            "Typically ptp / rpc."
        ),
        aliases=["ptp rate", "promise to pay rate"],
        tags=["collections", "conversion"],
    ),
    KPIDefinition(
        name="PTP Conversion",
        definition=(
            "Share of PTPs that converted into an actual payment by the "
            "promised date. Typically payments_received / ptp_count."
        ),
        aliases=["ptp conversion", "kept promise", "ptp kept rate"],
        tags=["collections", "conversion"],
    ),
    KPIDefinition(
        name="Broken Promise Rate",
        definition="Share of PTPs that did NOT pay by the promised date.",
        aliases=["broken promise", "btp rate"],
        tags=["collections", "leakage"],
    ),
    KPIDefinition(
        name="DPD Bucket",
        definition=(
            "Days-Past-Due bucket. Common buckets: 0-30 (pre-bucket), "
            "31-60, 61-90, 91-120, 120+. 'predue' = upcoming installments "
            "not yet due; 'postdue' = installments past due_date."
        ),
        aliases=["dpd", "days past due", "bucket"],
        tags=["collections", "risk"],
    ),
    KPIDefinition(
        name="Predue Campaign",
        definition=(
            "Outbound campaign targeting customers whose installment is "
            "due in the next N days (typically 1-7 days before due_date)."
        ),
        aliases=["pre-due", "predue", "early reminder"],
        tags=["collections", "campaign"],
    ),
    KPIDefinition(
        name="Postdue Campaign",
        definition=(
            "Outbound campaign targeting customers whose installment is "
            "past due_date. Bucketed by DPD age."
        ),
        aliases=["post-due", "postdue", "delinquent", "overdue"],
        tags=["collections", "campaign"],
    ),
    KPIDefinition(
        name="Retry Funnel",
        definition=(
            "Multi-attempt dial funnel — connectivity gain per retry attempt "
            "and the point of diminishing returns."
        ),
        aliases=["retries", "retry rate", "attempt funnel"],
        tags=["collections", "operational"],
    ),
    KPIDefinition(
        name="Average Handle Time (AHT)",
        definition="Average duration of connected calls.",
        aliases=["aht", "handle time", "call duration"],
        tags=["collections", "operational"],
    ),
    KPIDefinition(
        name="Cost per RPC",
        definition="Operational cost (telephony + agent time) per RPC.",
        aliases=["cost per rpc", "cprp"],
        tags=["collections", "unit-economics"],
    ),
    # Samvaad Volume Dashboard hint (dashboard 243): typical volume metrics
    KPIDefinition(
        name="Daily Call Volume",
        definition=(
            "Total dialled calls per day, typically split by lender × product × "
            "campaign × channel. The headline metric on the Samvaad Volume Dashboard."
        ),
        aliases=["call volume", "daily volume", "dial volume"],
        tags=["collections", "volume"],
    ),
]


_ORG_SCHEMAS: list[KPIDefinition] = [
    # ── org_id → real domain string ───────────────────────────────────
    # Query hint: "memory_recall('idfc org_id')" returns this.
    KPIDefinition(
        name="org_id:IDFC First Bank",
        definition="org_id = 'idfc.com'",
        aliases=["idfc org_id", "idfc.com", "IDFC org"],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:Axis Bank",
        definition="org_id = 'axisbank.com'",
        aliases=["axis org_id", "axisbank.com", "Axis org"],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:Mahindra Finance",
        definition="org_id = 'mahindrafinance.com'",
        aliases=[
            "mahindra org_id", "mahindra finance org_id",
            "mahindrafinance.com", "mahindra", "mahindra finance",
            "MMFSL", "mahindrafinance",
        ],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:Cholamandalam",
        definition="org_id = 'chola.com'",
        aliases=["chola org_id", "chola.com", "cholamandalam org_id"],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:Tata Capital",
        definition=(
            "Tata Capital uses MULTIPLE org_ids — always filter with IN clause: "
            "org_id IN ('tatacapital-outbound.com','tatacapital-housing.com',"
            "'tatacapital-welcomecall.com','tata-capital-hybrid.com',"
            "'TCHFL-collections.com','TCHFL-housing.com','TCHFL-welcomecall.com'). "
            "Primary volume org: 'tatacapital-outbound.com'."
        ),
        aliases=["tata org_id", "tata capital org_id", "tatacapital org_id"],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:SBI Life",
        definition="org_id IN ('sbilife.co.in', 'sbilife-sep.co.in')",
        aliases=["sbi life org_id", "sbilife org_id"],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:LIC",
        definition="org_id = 'licindia.com'  -- NOT licindia.in",
        aliases=["lic org_id", "licindia.com"],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:Cred Resolve",
        definition="org_id = 'credresolve.com'",
        aliases=[
            "cred resolve org_id", "credresolve org_id",
            "credresolve.com", "credresolve", "cred resolve",
            "CreResolve org_id", "CredResolve",
        ],
        tags=["org_id", "collections"],
    ),
    KPIDefinition(
        name="org_id:DPD Zero",
        definition="org_id = 'dpdzero.com'",
        aliases=[
            "dpdzero org_id", "dpdzero.com", "dpdzero",
            "DPDZero", "DPD Zero", "dpd zero org_id",
        ],
        tags=["org_id", "collections"],
    ),

    # ── per-org agent_variables schemas ───────────────────────────────
    # Query hint: "memory_recall('idfc.com schema')" returns field names.
    KPIDefinition(
        name="schema:idfc.com",
        definition=(
            "org_id=idfc.com (IDFC First Bank). PATTERN A — single string disposition. "
            "final_agent_variables.agent_variables keys: "
            "disposition (string: promise_to_pay | refused_to_pay | other), "
            "promised_to_pay (bool string 'True'/'False'), refused_to_pay (bool string), "
            "lender_name, product_type (values seen: 'Two Wheeler Loan', "
            "'Consumer Durable Loan', 'personal'), loan_number, EMI_amount, days_due, "
            "late_charge, Penal_charges, Bounce_charges, mandate_bank, payment_link, "
            "late_reason, dispute_reason, refused_to_pay_reason, is_dispute, user_busy, "
            "partial_payment, payment_failure, is_on_call_payment, already_paid, "
            "summary, camp_segment, optimal_ptp_datetime, connected_call_count. "
            "SQL: JSONExtractString(final_agent_variables,'agent_variables','disposition')"
        ),
        aliases=["idfc schema", "idfc fields", "idfc disposition fields", "idfc.com schema",
                 "idfc agent_variables"],
        tags=["org:idfc.com", "schema", "agent_variables", "pattern_a"],
    ),
    KPIDefinition(
        name="schema:axisbank.com",
        definition=(
            "org_id=axisbank.com (Axis Bank). PATTERN B — N boolean flags, no single "
            "disposition string. final_agent_variables.agent_variables keys: "
            "final_disposition (composite, often 'na' until set), "
            "disposition_ptp ('true'|'false'), disposition_rtp, disposition_fptp, "
            "disposition_callback, disposition_settlement, disposition_partialpayment, "
            "disposition_dispute, disposition_escalation, disposition_alternatenumber, "
            "disposition_alreadypaidclaim. "
            "DPD / financial fields: last_cr_dpd (int days past due), due_date (DD-MM-YYYY), "
            "cutoff_date, balance_outstanding, final_overdue, sanction_limit. "
            "NOTE: Axis runs multiple products and campaigns (e.g. CC PDM = Credit Card "
            "Pre-Due Management). Always check camp_segment or product_type in "
            "agent_variables to isolate a specific product before comparing KPIs. "
            "SQL: JSONExtractString(final_agent_variables,'agent_variables','disposition_ptp')"
        ),
        aliases=["axis schema", "axisbank schema", "axisbank.com schema",
                 "axis disposition fields", "axis agent_variables"],
        tags=["org:axisbank.com", "schema", "agent_variables", "pattern_b"],
    ),
    KPIDefinition(
        name="schema:mahindrafinance.com",
        definition=(
            "org_id=mahindrafinance.com (Mahindra Finance). PATTERN A — single string "
            "disposition. final_agent_variables.agent_variables keys follow the same "
            "structure as idfc.com: disposition (promise_to_pay | refused_to_pay | other), "
            "product_type, loan_number, EMI_amount, days_due, payment_link. "
            "Confirm exact fields via a 5-row sample if queries return unexpected nulls. "
            "SQL: JSONExtractString(final_agent_variables,'agent_variables','disposition')"
        ),
        aliases=["mahindra schema", "mahindrafinance schema", "mahindrafinance.com schema",
                 "mahindra agent_variables"],
        tags=["org:mahindrafinance.com", "schema", "agent_variables", "pattern_a"],
    ),
    KPIDefinition(
        name="schema:credresolve.com",
        definition=(
            "org_id=credresolve.com (Cred Resolve). PATTERN A — single string disposition. "
            "final_agent_variables.agent_variables: disposition (promise_to_pay | "
            "refused_to_pay | other). Confirm additional fields via a 5-row sample. "
            "SQL: JSONExtractString(final_agent_variables,'agent_variables','disposition')"
        ),
        aliases=["cred resolve schema", "credresolve schema", "credresolve.com schema"],
        tags=["org:credresolve.com", "schema", "agent_variables", "pattern_a"],
    ),
    KPIDefinition(
        name="schema:tatacapital-outbound.com",
        definition=(
            "org_id=tatacapital-outbound.com (Tata Capital outbound collections). "
            "Disposition schema not yet confirmed — run a 5-row sample of "
            "final_agent_variables before writing disposition SQL. "
            "Other Tata org_ids (housing, welcomecall, hybrid, TCHFL) may have "
            "different schemas — sample each separately."
        ),
        aliases=["tata schema", "tata capital schema", "tatacapital schema",
                 "tatacapital-outbound schema"],
        tags=["org:tatacapital-outbound.com", "schema", "agent_variables", "unconfirmed"],
    ),
    KPIDefinition(
        name="schema:dpdzero.com",
        definition=(
            "org_id=dpdzero.com (DPD Zero — collections outsourcing platform). "
            "Disposition schema not yet confirmed — run a 5-row sample of "
            "final_agent_variables before writing disposition SQL. "
            "Likely PATTERN A (single disposition string) but verify first."
        ),
        aliases=["dpdzero schema", "dpdzero.com schema", "dpd zero schema",
                 "dpdzero agent_variables"],
        tags=["org:dpdzero.com", "schema", "agent_variables", "unconfirmed"],
    ),
]


def seed_collections(library: KPILibrary) -> None:
    """Vasooli Bhai's seed — lenders, loan products, dispositions, collections KPIs."""
    for lender in _COLLECTIONS_LENDERS:
        library.upsert_product(lender)
    for product in _LOAN_PRODUCTS:
        library.upsert_product(product)
    library.upsert_dispositions(_COLLECTIONS_DISPOSITIONS)
    for kpi in _COLLECTIONS_KPIS:
        library.upsert_kpi(kpi)
    for schema in _ORG_SCHEMAS:
        library.upsert_kpi(schema)


# ══════════════════════════════════════════════════════════════════════
# SALES — Rocket Singh's seed
# ══════════════════════════════════════════════════════════════════════


# Sales orgs observed in EngagementFacts (production samples, 2026-05-18).
_SALES_ORGS: list[ProductMapping] = [
    ProductMapping(
        canonical="IDFC Sales",
        aliases=["idfcsales.com", "idfcsales", "IDFC Sales Team"],
    ),
    ProductMapping(
        canonical="IndiaMART",
        aliases=["indiamart.com", "indiamart", "India MART", "IndiaMart"],
    ),
    ProductMapping(
        canonical="JustDial",
        aliases=["justdial.com", "justdial", "Just Dial", "JD"],
    ),
    ProductMapping(
        canonical="Urban Company",
        aliases=["urbancompany.com", "urbancompany", "UC"],
    ),
    ProductMapping(
        canonical="Fi Money",
        aliases=["fi.money", "fi money", "FiMoney"],
    ),
    ProductMapping(
        canonical="Carrum",
        aliases=["carrum.com"],
    ),
    ProductMapping(
        canonical="LendaHand India",
        aliases=["lendahandindia.org", "LendaHand"],
    ),
]

# Generic sales dispositions used in B2B outbound. Lender-specific overrides
# will be learned via memory_save_kpi.
_SALES_DISPOSITIONS = DispositionVocabulary(
    product="sales_default",
    code_to_meaning={
        "INT": "Interested — qualified, advance to next stage",
        "NI": "Not Interested",
        "CB": "Callback — prospect asked to be called later",
        "WRONG_PERSON": "Wrong person — needs routing",
        "MEETING_SET": "Meeting scheduled / demo booked",
        "REQ_INFO": "Requested more information",
        "DNC": "Do-Not-Contact — opt out",
        "ALREADY_CUSTOMER": "Already a paying customer",
        "BUDGET_NO": "Budget rejection",
        "TIMING_NO": "Wrong timing — revisit later",
        "VOICEMAIL": "Hit voicemail",
        "BUSY": "Number busy",
        "NA": "No answer",
    },
)


_SALES_KPIS: list[KPIDefinition] = [
    KPIDefinition(
        name="Pipeline Coverage",
        definition=(
            "Ratio of open-pipeline value to quota. Standard sales-ops KPI; "
            "3x coverage is industry common for healthy pipeline."
        ),
        aliases=["coverage", "pipeline ratio", "pipeline-to-quota"],
        tags=["sales", "pipeline"],
    ),
    KPIDefinition(
        name="Win Rate",
        definition=(
            "Closed-won deals divided by closed (won + lost) over a period. "
            "Often segmented by deal size, segment, source."
        ),
        aliases=["win rate", "close rate", "deal conversion"],
        tags=["sales", "pipeline"],
    ),
    KPIDefinition(
        name="Connect Rate (Sales)",
        definition=(
            "Share of outbound calls that connect to a decision-maker. "
            "Equivalent to collections' RPC rate but scored against sales personas."
        ),
        aliases=["sales connect rate", "connect %"],
        tags=["sales", "operational"],
    ),
    KPIDefinition(
        name="Meeting Set Rate",
        definition=(
            "Share of connects that result in a meeting booked / demo set. "
            "Typically meetings_set / connects."
        ),
        aliases=["meeting rate", "demo set rate", "appointment rate"],
        tags=["sales", "conversion"],
    ),
    KPIDefinition(
        name="Lead-to-Opportunity",
        definition="Share of leads that progress to a qualified opportunity.",
        aliases=["l2o", "lead conversion"],
        tags=["sales", "funnel"],
    ),
    KPIDefinition(
        name="SQL / MQL Rate",
        definition=(
            "Sales-qualified-leads to marketing-qualified-leads conversion ratio."
        ),
        aliases=["sql rate", "mql rate", "qualification rate"],
        tags=["sales", "funnel"],
    ),
    KPIDefinition(
        name="Average Deal Size",
        definition="Mean closed-won contract value over a period.",
        aliases=["avg deal size", "acv", "deal size"],
        tags=["sales", "pipeline"],
    ),
    KPIDefinition(
        name="Sales Cycle Length",
        definition="Median days from opportunity-created to closed-won.",
        aliases=["cycle length", "sales velocity"],
        tags=["sales", "pipeline"],
    ),
    KPIDefinition(
        name="DNC Rate",
        definition=(
            "Do-Not-Contact opt-out rate per period. A compliance + brand "
            "health signal — high DNC suggests targeting or messaging issues."
        ),
        aliases=["dnc rate", "opt-out rate"],
        tags=["sales", "compliance"],
    ),
]


def seed_sales(library: KPILibrary) -> None:
    """Rocket Singh's seed — sales customer orgs, sales KPIs, sales dispositions."""
    for org in _SALES_ORGS:
        library.upsert_product(org)
    library.upsert_dispositions(_SALES_DISPOSITIONS)
    for kpi in _SALES_KPIS:
        library.upsert_kpi(kpi)


# Back-compat: tests + earlier callers may import seed_library.
def seed_library(library: KPILibrary) -> None:
    """Combined seed — both domains. Used for tests and dev sandboxes only."""
    seed_collections(library)
    seed_sales(library)
