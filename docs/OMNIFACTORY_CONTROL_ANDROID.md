# OmniFactory Control · Android pilot 0.1.0

Separate application package `ua.omnifactory.control.mobile`. Capacitor
bundles local HTML/CSS/JS; it does not load the remote site in a WebView.
Owner-only, read-only pilot. GEN-OS and OmniFactory Control have separate
application identifiers, credentials, API routes, and signing keys.

## Five screens

- Overview: first-party bot heartbeat coverage and aggregate counts of new
  and overdue leads, support replies waiting. Counts may overlap.
- Bots: persisted verified heartbeat of Food_Porn and NumerologicsBot.
- Sites: existing managed-web snapshot and Railway observation for GEN-OS
  and NumerologyPortal; freshness always displayed. Refresh reads stored
  records, not a newly-triggered deployment or remote operation.
- Releases: actual GEN-OS Mobile Release Studio records and gates. No APK
  secrets, trust escalation, or release actions inside the app.
- Profile: read-only role, expiry, language and sign-out.

No client names, contact data, messages, order details, personal finance
records, arbitrary provider responses or tokens are presented in these
screens. There is no local/offline cache. Demo data is fabricated and
visibly labelled, and cannot navigate to privileged external actions.
If a live snapshot fails, the screen reports it as unavailable.

## Device handoff

1. Open the installed app, choose Sign in. It creates a high-entropy
   proof in memory and POSTs only its SHA-256 hash to
   `/api/control-mobile/v1/device-start`.
2. See a random six-digit challenge code (five-minute expiry). Tap
   Open browser and sign in to the actual OmniFactory website if needed.
   The URL contains a random correlator, **not** the code, proof or token.
3. On the owner-only browser screen enter the digits and explicitly confirm
   a read-only device grant. Existing web session + CSRF + active Nexus owner
   and operator permissions are required. Five wrong codes lock the request.
4. Return to the app and tap Complete sign-in. One-time redeem requires the
   original phone proof, never the browser password. Web cookies cannot
   authorize native routes. A short-lived opaque bearer (up to 60 minutes)
   is hashed at rest, isolated from existing web credentials, and bound
   to the still-valid originating web session. Role and session are rechecked
   on every request. API only accepts fixed snapshot and logout paths,
   plus two pairing endpoints.
5. Exit clears the token in app memory; server revoke is attempted. No
   auto-re-authentication or token persistence. After five minutes in the
   background, or expiry, the app requires a new handoff. Browser logout
   or loss of owner/operator permission invalidates the mobile grant.

The owner can revoke all mobile grants (and outstanding approved challenges)
at Admin → OmniFactory Control → Mobile access:
`/account/control-device/security`. This does not revoke web sessions.

Requests changing data, release publication/withdrawal, settings, client
operations, payments, or provisioning are **not** supported in the mobile API.
The app opens only a fixed allowlist of management pages in the system browser,
on an explicit tap. The existing website prompts for its own confirmation.
No embedded remote WebView, no background control, no silent updates.

## Build and installation

CI `OmniFactory Control Android` verifies owner handoff + read-only data routes,
Chromium screens and browser mock, PostgreSQL upgrade/downgrade/upgrade,
APK package/signature/manifest, and actual APK launch on Android 14 emulator.
Physical-device acceptance remains a separate check. Download the private
`OmniFactory-Control-Pilot` artifact. APK uses a temporary debug signer by
default (debuggable disabled). A temporary signature can change between
builds; reinstalling the pilot may be necessary. It does not affect server data.

For permanent upgrades, configure a **distinct private signing key** for
Control only, not the GEN-OS keystore. Protected GitHub main CI optionally
accepts these secrets: `OMNI_CONTROL_ANDROID_KEYSTORE_B64`,
`OMNI_CONTROL_ANDROID_KEYSTORE_PASSWORD`,
`OMNI_CONTROL_ANDROID_KEY_ALIAS`,
`OMNI_CONTROL_ANDROID_KEY_PASSWORD`; set variable
`OMNI_CONTROL_ANDROID_SIGNER_SHA256` to the permanent certificate digest
(lowercase hex). Never put keys or passwords in repository, app, logs or chat.
Partial configuration fails closed. No publication or release staging is
performed by this pipeline. The mobile Release Studio remains configured for
GEN-OS; registering Control's own delivery channel is future work once
signing and private distribution are agreed.

Server needs the new migration `20261225_portal_59_control`, durable existing
OmniFactory PostgreSQL/Neon, existing owner/operator configuration. No new
external credentials or personal data are required for browser handoff.

## Further identity linking (not activated in this pilot)

The canonical identity remains the existing OmniFactory `Customer.id`.
Browser-to-mobile pairing issues a scoped grant to that exact record; it
never registers a new account or crosses into GEN-OS's separate identity DB.
The current browser login is the only authentication channel used here.

Future Google/Gmail, Facebook and email or recovery-key sign-in should map
explicitly verified identities to the same customer identifier, on the web
server: provider issuer + stable subject (unique), verified OAuth state/nonce
and appropriate proof of control, with an authenticated session plus explicit
re-authentication before linking or unlinking. Do not auto-link by matching
email, display name, phone number or claims from the mobile UI. Recovery keys
and financial/privileged step-up must remain separate, revocable and scoped;
do not transmit raw keys in URLs or store them in the app. Never use the
GEN-OS pilot key as an OmniFactory credential. Provider configuration and a
separate tested release are required before these methods appear as active.
