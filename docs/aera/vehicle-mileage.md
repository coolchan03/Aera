# Aera — vehicle evidence and mileage

Development handoff, not a production release. Based on SlowBooks Pro 2026
v2.32.0, upstream commit `9b7ae33a87ba53f60f84426cc2724f3b99b56637`.
SlowBooks Pro 2026 — originally created by Trent Von Holten.
Retain the original LICENSE and attribution.

## Operator workflow

Open **Banking → Vehicles & Mileage**. Register the vehicle, select the calendar
year (1900–2199), and record verified opening/closing odometer readings. Record
trips with a date, odometer endpoints, category, purpose and optional route.
Business trips require a purpose. Record every category, including commuting;
unlogged distance is unclassified, not automatically personal mileage. Trip
edits use revision checks. Void incorrect trips with a reason, and archive a
vehicle instead of deleting its history.

Use **Link posted expense** to locate an eligible journal split by year and/or
exact split ID. The link does not make a journal, adjust account balances, or
change the basis of any posting. Current scope: expense account, direct source
(`manual`, `expense`, `cc_charge`, `bank_entry`), `both` basis. Actual expense
credits reduce the total. Bills, bill settlements, checks not represented by
these sources, depreciation, asset cost, inventory and basis-only entries are
not covered by this first link policy. Review corrections and re-link deliberately;
a stale source is excluded from the current total. Unlinking preserves the old
snapshot, retires the claim and permits a deliberate new claim with a new ID.

Export JSON evidence for review. Neither standard mileage nor actual-expense
method is selected. Taxora must choose and verify the appropriate method and
prevent duplicate tax deductions. This draft export lacks the complete shared
company/package identity, mapping and approval envelope required by the existing
Taxora specification. It must not be treated as an enabled Taxora exchange.

## Source ownership and API

- `app/models/vehicle_mileage.py`: four additive company-local evidence tables.
- `app/schemas/vehicle_mileage.py`: exact decimal-string odometers, bounded IDs,
  stable UUIDs, revisions, dates and classifications.
- `app/services/vehicle_mileage.py`: overlap/order/coverage rules, report totals,
  existing GL expense eligibility, source fingerprints and stale-source checks.
- `app/routes/vehicle_mileage.py`: real FastAPI routes under `/api/vehicle-mileage`,
  wired through the existing company database and main authorization middleware.
- `app/static/js/vehicle_mileage.js`: unified navigation page, native dialog and
  API wrapper, context checks, current JSON export. No alternate frontend.
- `migrations/versions/a82b3c40e7d5_vehicle_mileage.py`: additive migration.

Endpoints: GET/POST `/vehicles`; PUT `/vehicles/{id}`; GET
`/vehicles/{id}/annual/{year}`; POST `/vehicles/{id}/trips`; PUT
`/vehicles/{id}/trips/{trip}`; POST `/vehicles/{id}/trips/{trip}/void`;
PUT `/vehicles/{id}/readings/{year}` (revision 0 creates); GET
`/expense-candidates?year=2026&offset=0&limit=100` (optional `line_id`);
POST `/vehicles/{id}/expenses`; DELETE `/vehicles/{id}/expenses/{link}`.
Create requests carry `record_id` UUID; expense creation additionally carries
the selected source line ID, source SHA-256, and category. Use the same UUID
on retry, never recycle a retired ID. Annual evidence uses exact integer
hundredths of a mile, then serializes fixed decimal strings; percentages round
half-up to two places. A zero or unknown denominator has no percentage.

All trip/readings/link changes use the existing closing date controls. All
ordinary writes use the existing SQLAlchemy audit hooks. Trip mutations lock
the vehicle row before validation; expense claims lock the source ledger row,
with a uniqueness constraint on the current claim. Existing SQLite immediate
write locking is reused. PostgreSQL-specific row lock and deadlock behavior is
not yet verified. UUID uniqueness is company-local; export integration needs
permanent company identity. The source fingerprint detects changed/replaced
or missing content, but it is not a native immutable split GUID; an identically
recreated source with identical IDs and timestamps may be indistinguishable.
Reports are live evidence reads, not immutable issued snapshots. Adjacent-year
reading corrections that require changing both sides of a shared boundary need
an eventual atomic correction workflow. Odometer rollover and replacement are
not supported. Very large trip histories are not yet paginated.

## Migration and verification

Use only a verified backup/copy of a healthy company file. Apply the patch to
its exact prerequisite source tree, install the upstream requirements using a
P:-local environment once storage has been repaired and independently backed up,
and run the normal application migration workflow. The new revision is
`a82b3c40e7d5` after `a81b2f39d6c4`. Never downgrade a populated vehicle register;
the migration refuses. Restore the verified prior backup instead. Test existing
ledger and attachment continuity before allowing actual client data.

`tests/test_vehicle_mileage.py` is available for the normal authenticated test
suite. Its two concurrency tests create independent temporary DB connections.
The handoff evidence includes a route-only harness used here because full app
startup dependencies were unavailable. It uses real SQLite migrations and audit
hooks, but intentionally substitutes the auth/startup boundary. The Chromium
fixture exercised the production UI scripts against TestClient without a browser
network connection; the full app HTTP navigation failed due to environment
policy. Full authenticated middleware, role behavior, PostgreSQL, encrypted
company restoration, browser navigation, packaging and complete regression suite
are separate acceptance gates. A fresh UI UX Pro Max generator run was unavailable;
the saved pinned guidance and existing accessible modal/keyboard behavior were
reused. No new runtime packages, no tax rates, no local drive writes.
