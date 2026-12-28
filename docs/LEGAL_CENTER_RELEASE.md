# OmniFactory — legal information center (2026-12-28 / 1)

Public canonical routes:
- `/legal` (Ukrainian primary, `?lang=ru`, `?lang=en`)
- `/legal/{terms|privacy|cookies|contact|offer|confidentiality|communications}`
- `/legal/{slug}/pdf` — PDF generated from the same versioned content as HTML.
- Legacy public aliases `/privacy`, `/privacy.html`, `/terms`, `/offer`, `/offer.html`, `/refund`, `/cookies` route to the current information, not the old WebFactory templates.

The public footer uses the existing CMS group `legal`; a canonical link to the center is a fixed fallback if no visible CMS row supplies it. Existing stored footer labels, links, visibility and ordering are not modified. Academy, public site map, registration, inquiry and account security also link to the information. No new migration, consent record, payment, subscription or external action.

Content reflects implemented code (account and session controls, project attachment/access checks, profile export and deletion request, public metrics module, local builder drafts) with limitations. It is not an active commercial offer, final privacy compliance assessment, NDA, DPA, intellectual-property assignment or certification. Separate project contracts remain necessary.

Before commercial launch, owner/counsel must confirm:
- Actual operator/controller, registration, legal form, required tax/register identifiers, address, official business/rights contacts and any required designation.
- Data inventory: purposes/lawful bases, actual processors and agreements, regions/transfers, retention/deletion/backup, special categories and legal duties, vendor and hosting safeguards.
- Product-specific pricing, applicable taxes, payment method and confirmed payment flow; acceptance and termination/refund terms consistent with mandatory consumer rights and markets.
- Separate explicit communication choices and effective channel opt-out; no marketing on this release.
- NDA/DPA/rights, project-specific scopes, external integration permissions and terms.
- Current Ukrainian law and any applicable foreign legislation reviewed by counsel; translation review.

The PDF assets are subsets of DejaVu Sans and Bold, with the bundled original Bitstream Vera/DejaVu licence notice. Cyrillic and common punctuation are embedded; no external font fetch or dependency at runtime. Existing reportlab dependency is used.

Regression: `pytest tests/test_legal_center.py` (part of Showcase Quality). Public routes and PDF were checked in all three languages, CMS custom rows preserved and fallback works without storage. Browser checked 72 viewport states in Chromium (320/390/1440) with a migrated, disposable SQLite database, real footer link and PDF download.
