# Mobile Release Studio · GEN-OS / Android

OmniFactory owns only release metadata and the operator-controlled active offer.
GEN-OS remains a separate service and account database. A native APK is not
published merely because the build succeeded. iOS distribution is not connected.

## Setup (one-time, by administrator)

- Configure a durable `OMNI_PORTAL_DATABASE_URL` (existing OmniFactory
  PostgreSQL/Neon), migrations through `20261225_portal_58_mobile`, operator
  role and `OMNI_NEXUS_OWNER_ID`. The studio only permits a separately
  allowlisted operator who is also Nexus owner.
- Retain the permanent Android signing key in a protected CI secret. Never
  put it in Git, an artifact, a web form or the OmniFactory DB.
- Enable **Immutable releases** in GEN-OS repository settings. The published
  release must report `immutable: true` through the GitHub REST API so a browser
  handoff cannot later serve a replaced tag/asset.
- On OmniFactory Railway set `OMNI_GENOS_ANDROID_SIGNER_SHA256` (lowercase hex
  certificate digest), `OMNI_MOBILE_RELEASE_INGEST_TOKEN` (32–128 URL-safe
  random characters). Set the corresponding CI token in GEN-OS separately.
  No token value is displayed by the studio. Rotating a mismatching signer
  fails closed; Android does not upgrade an installation signed with a
  different certificate. A lost signing key is not fixed by republishing.
- Optional `OMNI_MOBILE_GENOS_GITHUB_READ_TOKEN`: fine-grained token restricted
  to GEN-OS, contents/releases read only. In the **repository-only** mode,
  signed asset bytes are verified through GitHub's authenticated asset API.
  Authorization is never passed to CDN redirects and never embedded in
  download URLs. No access grant or repository visibility is changed.
  Without this token a private release cannot be published. In public mode
  both GitHub release metadata and exact APK bytes must be readable without
  auth. Neither mode proxies the APK from OmniFactory.

## Pipeline / contract

After real APK signature, package, launch UI checks and creation of a canonical
GitHub Release asset (not a private Actions artifact), trusted GEN-OS CI may
stage a metadata-only candidate:

`POST https://omnifactory.up.railway.app/api/mobile-release-studio/v1/gen-os/android/candidates`

Bearer header using the dedicated ingest token; Content-Type application/json.
Body ≤ 8 KiB; exact fields:

```json
{
  "schema": 1,
  "app": "gen-os",
  "platform": "android",
  "channel": "stable",
  "package": "ua.omnifactory.genos.mobile",
  "version_code": 4,
  "version_name": "0.3.1",
  "sha256": "<64 lowercase hex APK SHA-256>",
  "signer_sha256": "<64 lowercase hex signer certificate SHA-256>",
  "bytes": 5242880,
  "url": "https://github.com/BondarevEugene/GEN-OS/releases/download/v0.3.1/GEN-OS.apk",
  "published_at": "2026-12-25T00:00:00Z",
  "notes": "Short human-readable release notes",
  "source_commit": "<40 lowercase hex commit>",
  "run_id": 123456,
  "signature_verified": true,
  "launch_verified": true
}
```

These are illustrative fields, not an actual APK or valid publication. At ingress
the timestamp is the CI build timestamp; public `published_at` represents
the actual owner publication. Repeated identical receipts are idempotent;
a different APK/metadata for an existing versionCode is rejected. Private
Actions artifacts are explicitly not downloadable update offers.

Owner visits `/admin/sites/mobile` from Admin → Sites → Mobile Release Studio.
Candidates show CI provenance and signing pin. On explicit publish confirmation,
OmniFactory verifies the canonical tag, `immutable: true`, exact resolved tag
commit against the CI commit, release asset name/size/digest,
downloads the exact bytes with bounds and compares SHA-256 to the CI receipt.
The CI token and permanent signer pin supply trusted signature/launch
attestation; OmniFactory does not itself have the Android signing key or SDK.
A monotonic, revision-checked transaction then activates the offer and writes
an audit row. Errors and timeouts fail closed; nothing is auto-published.

The app checks over TLS:

`GET https://omnifactory.up.railway.app/mobile/releases/gen-os/android/stable.json`

404 = no offer; 503 = storage or pin not trustworthy. 200 returns the candidate's
public fields except `source_commit`, `run_id`, `signature_verified`,
`launch_verified` (with actual UTC publication timestamp). No cookies, private
account records, tokens or personal data are returned. In repository-only mode
the browser download requires an authorized GitHub account; the APK does not
become public. **Metadata itself is publicly readable**, explicitly confirmed
by the owner on publication. No credentials are contained in the URL.

The client must check app/platform/package/channel, monotonic versionCode,
signer pin and canonical link, and offer the update via the system browser.
Android confirms the installation and verifies package signature continuity.
There is no silent install, remote app manipulation or automatic downgrade.
For cryptographic verification of bytes before direct install, a future native
downloader must verify SHA-256 and package signer before invoking the installer;
the current browser handoff is not such a downloader.

A withdrawn offer returns 404 and retains the highest published versionCode.
Already installed versions are not changed; to remediate, release a fixed build
with a **higher** versionCode. Accepted candidates, completed publication, asset verification failures and
withdrawal are recorded without sensitive credentials. Existing version/asset
metadata cannot be edited in place. Only the public offer pointer changes.

## Test boundaries

Local tests use synthetic APK bytes and mock transport; tests do not publish
real files, expose private repo content or operate on users' phones. The
workflow exercises authenticated owner/admin UI on real Chromium (320/390/1440),
SQLite and the PostgreSQL migration. Actual GEN-OS signing secrets, a real
verified release asset and physical device acceptance must be configured and
tested separately.


## Separate Control application / private delivery

Control has its own release records, high-water version code, revision, audit,
permanent signer pin, and CI token. Existing GEN-OS data and public manifest
are unchanged. Control release assets belong exclusively to the private
`BondarevEugene/OmniFactory-Control-Releases` repository (not the public
OmniFactory source repository). Owner-only Studio:
`/admin/sites/mobile/control`. No public Control manifest is exposed.

Required Control variables: `OMNI_CONTROL_RELEASE_INGEST_TOKEN`,
`OMNI_CONTROL_ANDROID_SIGNER_SHA256`. GitHub content-read credential can be
one `OMNI_MOBILE_RELEASES_GITHUB_READ_TOKEN` scoped **only** to GEN-OS and
OmniFactory-Control-Releases; dedicated `OMNI_MOBILE_GENOS_GITHUB_READ_TOKEN`
or `OMNI_MOBILE_CONTROL_GITHUB_READ_TOKEN` override the shared value when
provided. Never use a broad personal/CLI token. A missing or malformed
credential blocks verification. The Control repository must be private and
the release immutable; the service verifies its private tag target
`release_commit`, exact asset size and SHA-256. CI independently verifies
the public merged application `source_commit` ancestry.

Control app update offer is retrieved only with its valid owner/operator
bearer at GET `/api/control-mobile/v1/release` (native marker, no cookies),
and 404 when no owner-published offer. The application additionally compares
the installed package, actual certificate digest, increasing versionCode
and exact private GitHub URL. It opens that link **only after explicit tap**;
GitHub access and Android install confirmation still apply. No silent
install, no public APK distribution, no download proxy and no account tokens
in download URLs. Owner withdrawal stops the offer without downgrade.

The private release workflow dispatches on an explicitly selected source SHA;
automated candidate staging may be enabled only after the Control server
endpoint and private read credential are configured. Publishing the offer in
Studio remains a separate owner action.
