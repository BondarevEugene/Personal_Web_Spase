# Product marketing and finance, v1

The protected page `/support/growth/performance` is available to an existing
support operator with the finance scope. It reads bounded aggregate reports
from Food_Porn and Numerology, and exact direction links in the existing
OmniFactory accounting register. No database joins across services, additional
accounting entries, API write calls, ad campaigns sent to providers, or customer
identifiers arrive at OmniFactory.

## Deployment order

1. Publish the Food_Porn marketing API on its existing admin service; it signs
   the request using the already configured finance source (exact canonical GET
   target, timestamp, HMAC-SHA256). No new credentials.
2. Publish the Numerology suite; the web portal supports the independent
   existing management read token from OmniFactory. Telegram Stars are not
   included in the portal report; do not assume a portal payment is a bot
   transaction.
3. Publish OmniFactory. An absent source/unsupported route/bad authorization,
   malformed, oversized, stale or mismatched response shows as unavailable,
   not zero. The initial release can safely be served when either product is
   still on the previous version.

Reports are read on request; no new worker, storage or per-request model charge.
Periods 7/30/90 are Kyiv calendar days including today's partial day. Each
counter has its own activity timestamp: distinct first tagged Food starts,
create actions, order time, successful dated paid receipt; Numerology counts
new opted-in registrations, non-test checkout creation and confirmed active
payment entitlements. None is a single cohort or funnel conversion rate.

## Campaign operation

- Create Food_Porn campaigns in the existing Mini CRM. Starts and orders are
  mapped by its existing acquisition rules; no retrospective marketing claim.
- Create Numerology campaign in the OmniFactory performance page. Short link
  redirects only to the fixed portal signup with an opaque campaign code and
  source. The client may decline attribution; registration still follows the
  existing access rules. New local mapping can be revoked or exported and is
  never sent as customer data to OmniFactory. Historical accounts without a
  recorded signup remain unknown. Public short-link counts are not unique.
- Account for actual advertising expenses under the exact copied direction
  `ads:<OmniFactory campaign UUID>` or `ads:food:<campaign code>`. Unregistered
  valid Numerology codes use `ads:num:<canonical code>` but do not imply
  independent verification by a provider. Do not post estimated budgets as
  actual spending.
- Studio sales/refunds/fees are assigned to the existing registry's exact
  direction; a won lead is not a paid order. Product receipt summaries are
  source reports, never added to the ledger sales again.

## Interpretation of monetary figures

UAH, USD, EUR and XTR are never added to one another or converted using an
invented rate. Food_Porn's verified dated UAH/XTR receipts are incomplete gross
receipts, including only existing attributed order types; undated Stars and
unreconciled refunds are explicitly disclosed. Numerology web reports only
verified active entitlement charges, excluding refunds/duplicates/sandbox.

For product campaigns gross ROAS compares the reported receipts to exact
book/currency expenses in the same calendar period, and is omitted if there
are competing expense books in that currency. CPA is spend / paid orders, not
CAC. Studio ROAS compares posted sales minus posted refunds to expenses by
book/currency. None of these ratios is profit or causal attribution. True CAC,
repeat-purchase rate, LTV and ROI require reliable distinct-buyer histories,
longitudinal retention and full cost allocation, not guessed values.
