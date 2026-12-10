# Agent 4 — UI, workflows, integrations and QA

Planning basis: 8–12 weeks total, with parallel capacity. Week bands are
estimates, not completion claims. The integrated source has a CLI and design
specifications but no accepted production desktop UI; all 109 checks remain
open.

## P0 — safe user workflows

1. **Authenticated security and permissions** — **Weeks 1–4; Open.** Depends on
   Agent 1's company identity/store boundary. Actor strings and --approve are
   not authenticated roles. Acceptance: user/role, company-scoped authorization,
   key/secret handling and sensitive-action approval are enforced at the service
   boundary and have denial, escalation and audit tests.
2. **Desktop shell and first end-to-end workflow** — **Weeks 2–6; Open.**
   Depends on stable CompanyService contracts and Agent 1's native acceptance.
   Acceptance: Windows user can open/create a company, navigate an accessible
   unified shell, review a transaction, see validation errors and complete an
   approved post; UI values reconcile to native output. Follow the required UI
   skill and design system.
3. **Generic import/export review flow** — **Weeks 2–6; Open.** Depends on
   validated models and permissions; bank feeds remain Agent 2's scope.
   Acceptance: CSV/XLSX/QIF/OFX/QFX/QBO/IIF/PDF/clipboard preview mappings,
   duplicates and errors before approval; exports reconcile to reports/source
   IDs and retries/reversals remain auditable.

## P1 — integrations and automation

1. **Taxora exchange and local AI/MCP** — **Weeks 5–9; Open.** Depends on
   permissions, stable export schema and provenance. Acceptance: versioned
   Taxora exchange catches stale hashes; Ollama, OpenClaw and Project Atlas
   tools are scoped/read-only by default, validate output deterministically and
   require approval for financial writes.
2. **Server and bank-sync operations** — **Weeks 6–10; Open.** Depends on Agent
   2 feed/consent APIs, authenticated service and one ledger-owning process.
   Acceptance: opt-in sync is restart-safe, observable, idempotent and never
   starts concurrent writers for one company.

## P2 — release coverage

1. **Android/web clients, accessibility and release QA** — **Weeks 9–12;
   Open.** Depends on accepted desktop service/API and P0/P1 security.
   Acceptance: supported workflows pass on target clients; accessibility,
   packaging, backup/restore, upgrade and failure-recovery evidence is retained.
