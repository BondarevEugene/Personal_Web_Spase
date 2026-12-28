# OmniFactory Reporting Center

Protected internal route `/admin/reports` in the shared operator console.
No database changes, new cloud service, paid API, scheduled delivery or
automatic bookkeeping are needed. The live report reads the existing
authoritative records.

## Catalog

* **Summary**: management KPI comparison, source and access coverage, all
  accessible detailed reports; no total across incompatible books/currencies.
* **Financial**: signed result by book/currency, monthly trends, direction
  breakdown, separate Mini CRM financial statements and the optional product
  marketing receipt API. These sources can overlap; never sum them with the
  accounting register. No invented balances or profit under accounting standards.
* **Accounting**: tax-review classification, current whole-month closure and
  pending issues, payment dates versus allocated tax periods and verified
  operational payments reconciled to the posted register. This is an internal
  control report, not a declaration or formal IFRS statement.
* **Management**: creation cohorts, activity against the previous equal-length
  interval, recorded support/project events, channels, labour and current
  backlog. A current status is never reconstructed for an earlier date.
* **Technical**: actual local audit/release/check history and current observed
  bot and website snapshots. Only the configured platform owner sees
  aggregate customer-cloud/security/role-audit information. No raw logs,
  credentials, PII, historical uptime estimates or fabricated deployment facts.

The period covers inclusive Kyiv local dates (up to 366 days), clipped
to the generation instant for timed events today. Accounting uses posting
calendar dates; tax allocation is explicitly separate. Remote Mini CRM periods
are separate source-defined calendar slices; if unsupported, the source
is marked unknown. Product acquisition receipt reports support up to 90 days
when that API is installed. Current health is a snapshot, not availability over
the selected calendar interval.

## Access and download

All entries require the existing authenticated platform operator. Finance
and accounting additionally require the existing finance role; the summary
omits those tables entirely for others. Book filters do not pretend to
filter global independent source totals. Current customer-cloud aggregate
data requires the exact configured platform owner. There are no customer
identifiers in reports. The user-defined accounting book/direction names
are treated as text, not as formulas.

PDF, Excel XLSX and semicolon CSV are produced on demand, with the generation
timestamp, selected dates, source and methodology. Each export is a new read;
it is not a stored, immutable historical audit snapshot. Excel sheet headers,
types and filters preserve numeric analysis; values above Excel's exact
precision are kept as text to avoid rounding. CSV neutralizes formula-like
strings. PDF repeats identity columns (book/currency/month) in wide table
parts. Extremely large PDF requests require a narrower period or tabular export.

Full ledger line-item CSV and source workflows remain in `/admin/analytics`;
the new report center does not change, copy or re-post payments. There is no
automatic delivery of financial records to email, Telegram or Drive.

## Verification

The tests cover migrated SQLite, actual operator session/roles, real seeded
register posting routes, exact periods, payment reconciliation, current versus
historic scope, CSV/XLSX/PDF same-data output, formula safety and mobile/desktop
navigation. Production source credentials and real finance amounts are not used.
