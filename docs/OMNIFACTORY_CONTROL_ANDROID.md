# OmniFactory Control · Android 0.2.0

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

## Build, private distribution and installation

Public source CI verifies the local app, authenticated backend/browser handoff,
PostgreSQL migrations and actual Android emulator launch using an ephemeral
verification APK. It **does not upload APK artifacts or receive permanent
signing secrets**. Physical-device acceptance remains a separate check.

Permanent distribution is exclusively the distinct private repository
[OmniFactory-Control-Releases](https://github.com/BondarevEugene/OmniFactory-Control-Releases).
Its private workflow checks an exact merged public source commit, builds on a
runner without signing secrets, signs on a separate fresh runner, verifies the
permanent Control certificate and actual Android launch. The owner downloads the
private signed APK. A previously installed debug pilot may require a **one-time**
reinstall; client data remain on the server. Never set keys in the public repo.

Control Studio registers its own verified private immutable release assets at
`/admin/sites/mobile/control`. Separate CI token, signer pin, immutable tag
target, byte hash and highest versionCode are verified. Its update metadata at
`/api/control-mobile/v1/release` requires a current Control owner/operator bearer.
The app compares package, installed signer digest and increasing versionCode,
and opens the canonical private GitHub download **only on an explicit tap**.
GitHub sign-in and Android installation confirmation still apply. No public
manifest, APK proxy, silent update, auto-publish or downgrade.

The backend requires migrations through
`20261225_portal_60_ctl_release` and durable OmniFactory PostgreSQL/Neon.
Existing owner/operator configuration is reused. No new credential is needed
for browser handoff, and no GEN-OS credential is accepted.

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

### Control 0.3.0 — доверенные устройства
Первое сопряжение подтверждается владельцем в браузере одноразовым кодом.
AndroidKeyStore создаёт отдельный неэкспортируемый EC P-256 ключ приложения.
Сервер связывает отпечаток публичного ключа SHA-256 с аккаунтом и названием
устройства; IMEI, SIM и аппаратные идентификаторы не запрашиваются.
Краткая access-сессия по-прежнему действует час. При перезапуске/истечении
приложение подписывает новый одноразовый серверный nonce (2 минуты) и получает
новую сессию без пароля и нового кода. Bearer не хранится на диске.
Права владельца и оператора проверяются при каждом запросе.
Одно устройство можно отозвать в /account/control-device/security,
все — там же или через смену пароля/завершение сеансов/восстановление.
После удаления приложения, отзыва или потери ключа требуется новый вход.
Control 0.2 остаётся совместимым и использует прежний короткий протокол.
