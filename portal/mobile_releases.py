"""Immutable CI-attested Android release records, owner-controlled offers.

CI can stage metadata, not publish offers. The owner confirms publication only
after the exact asset has been read and matched against the CI byte digest.
Android itself enforces package certificate continuity on installation.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import UTC, datetime
from http.client import HTTPException as TransportError
from http.client import HTTPSConnection
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import utcnow

APP = "gen-os"
PACKAGE = "ua.omnifactory.genos.mobile"
REPO = "BondarevEugene/GEN-OS"
REPO_URL = "https://github.com/" + REPO
MANIFEST_PATH = "/mobile/releases/gen-os/android/stable.json"
INGEST_PATH = "/api/mobile-release-studio/v1/gen-os/android/candidates"
TOKEN_ENV = "OMNI_MOBILE_RELEASE_INGEST_TOKEN"
PIN_ENV = "OMNI_GENOS_ANDROID_SIGNER_SHA256"
GITHUB_TOKEN_ENV = "OMNI_MOBILE_GENOS_GITHUB_READ_TOKEN"
SHARED_GITHUB_TOKEN_ENV = "OMNI_MOBILE_RELEASES_GITHUB_READ_TOKEN"
MAX_APK_BYTES = 100 * 1024 * 1024
MAX_BODY = 8 * 1024
MAX_RELEASES = 100
MAX_ACTIONS = 60
MAX_VERSION = 2_100_000_000
MAX_REVISION = 2**53 - 1
SHA_RE = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,128}\Z", re.ASCII)
URL_RE = re.compile(
    rf"{re.escape(REPO_URL)}/releases/download/([A-Za-z0-9][A-Za-z0-9._-]{{0,79}})"
    r"/([A-Za-z0-9][A-Za-z0-9._-]{0,127}\.apk)\Z", re.ASCII,
)
ASSET_HOSTS = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})
Code = Annotated[int, Field(ge=1, le=MAX_VERSION)]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$", min_length=64, max_length=64)]
Visibility = Literal["public", "repository"]


class ReleaseError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def signer_pin() -> str | None:
    value = os.getenv(PIN_ENV, "").strip().lower()
    return value if SHA_RE.fullmatch(value) else None


def ingest_configured() -> bool:
    return bool(signer_pin() and TOKEN_RE.fullmatch(os.getenv(TOKEN_ENV, "")))


def authorize_ingest(header: str) -> bool:
    return bool(ingest_configured() and hmac.compare_digest(
        header.encode(), ("Bearer " + os.environ[TOKEN_ENV]).encode(),
    ))


def github_read_token(dedicated_env: str) -> str | None:
    # A present dedicated credential takes precedence; malformed values fail closed.
    value = os.getenv(dedicated_env, "") or os.getenv(SHARED_GITHUB_TOKEN_ENV, "")
    return value if re.fullmatch(r"[A-Za-z0-9_-]{24,255}", value, re.ASCII) else None


def repo_read_configured() -> bool:
    return github_read_token(GITHUB_TOKEN_ENV) is not None


def safe_asset_url(value: str) -> tuple[str, str]:
    match = URL_RE.fullmatch(value)
    if not match or "." in {match.group(1), match.group(2)} or ".." in {match.group(1), match.group(2)}:
        raise ReleaseError("invalid")
    return match.group(1), match.group(2)


def iso_utc(value: str) -> str:
    # Explicit timezone required; canonical UTC output.
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value):
        raise ValueError("UTC build timestamp required")
    parsed = datetime.fromisoformat(value)
    if parsed.year < 2020 or parsed.year > 2100:
        raise ValueError("invalid timestamp")
    return parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class Candidate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schema_version: Literal[1] = Field(alias="schema")
    app: Literal["gen-os"]
    platform: Literal["android"]
    channel: Literal["stable"]
    package: Literal["ua.omnifactory.genos.mobile"]
    version_code: Code
    version_name: str = Field(min_length=1, max_length=40, pattern=r"^[0-9][0-9A-Za-z._+-]*$")
    sha256: Hash
    signer_sha256: Hash
    bytes: int = Field(ge=1, le=MAX_APK_BYTES)
    url: str = Field(max_length=320)
    published_at: str = Field(max_length=40)
    notes: str = Field(max_length=1000)
    source_commit: str = Field(min_length=40, max_length=40, pattern=r"^[a-f0-9]{40}$")
    run_id: int = Field(ge=1, le=MAX_REVISION)
    signature_verified: Literal[True]
    launch_verified: Literal[True]

    @field_validator("schema_version", "signature_verified", "launch_verified", mode="before")
    @classmethod
    def exact_scalar(cls, value, info):
        if info.field_name == "schema_version":
            if type(value) is not int or value != 1:
                raise ValueError("schema must be 1")
        elif type(value) is not bool or not value:
            raise ValueError("required verified gate")
        return value

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        try:
            safe_asset_url(value)
        except ReleaseError:
            raise ValueError("canonical GEN-OS release APK URL required") from None
        return value

    @field_validator("published_at")
    @classmethod
    def validate_timestamp(cls, value):
        return iso_utc(value)

    @field_validator("notes")
    @classmethod
    def validate_notes(cls, value):
        if any(ord(c) < 32 and c not in "\n\t" for c in value) or any(ord(c) == 127 for c in value):
            raise ValueError("plain text release notes required")
        return value.strip()


class MobileReleaseChannel(Base):
    __tablename__ = "portal_mobile_release_channels"
    app: Mapped[str] = mapped_column(String(24), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    high_water: Mapped[int] = mapped_column(Integer, nullable=False)
    active_code: Mapped[int | None] = mapped_column(Integer)


class MobileRelease(Base):
    __tablename__ = "portal_mobile_releases"
    version_code: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_name: Mapped[str] = mapped_column(String(40), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signer_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[str] = mapped_column(String(320), nullable=False)
    build_at: Mapped[str] = mapped_column(String(40), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    source_commit: Mapped[str] = mapped_column(String(40), nullable=False)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    staged_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    visibility: Mapped[str | None] = mapped_column(String(16))
    asset_verified_at: Mapped[datetime | None] = mapped_column(DateTime)

    @property
    def candidate_fields(self):
        return {
            "version_code": self.version_code, "version_name": self.version_name,
            "sha256": self.sha256, "signer_sha256": self.signer_sha256, "bytes": self.size_bytes,
            "url": self.url, "published_at": self.build_at, "notes": self.notes,
            "source_commit": self.source_commit, "run_id": self.run_id,
        }

    @property
    def pipeline_url(self):
        return REPO_URL + "/actions/runs/" + str(self.run_id)

    @property
    def commit_url(self):
        return REPO_URL + "/commit/" + self.source_commit

    @property
    def pinned(self):
        return signer_pin() == self.signer_sha256

    def manifest(self):
        if self.status != "published" or not self.published_at or not self.asset_verified_at or not self.pinned:
            raise ReleaseError("unavailable")
        safe_asset_url(self.url)
        return {
            "schema": 1, "app": APP, "platform": "android", "channel": "stable", "package": PACKAGE,
            "version_code": self.version_code, "version_name": self.version_name, "sha256": self.sha256,
            "signer_sha256": self.signer_sha256, "bytes": self.size_bytes, "url": self.url,
            "published_at": self.published_at.replace(tzinfo=UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "notes": self.notes,
        }


class MobileReleaseAudit(Base):
    __tablename__ = "portal_mobile_release_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    version_code: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    result: Mapped[str] = mapped_column(String(24), nullable=False)
    actor: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


def channel(db) -> MobileReleaseChannel:
    state = db.get(MobileReleaseChannel, APP)
    if state is None:
        raise ReleaseError("unavailable")
    return state


def audit(db, operation, code, revision, actor, result):
    db.add(MobileReleaseAudit(
        operation=operation, version_code=code, revision=revision, actor=actor, result=result,
    ))


def _change(db, revision, **values):
    changed = db.execute(update(MobileReleaseChannel).where(
        MobileReleaseChannel.app == APP, MobileReleaseChannel.revision == revision,
    ).values(revision=revision + 1, **values)).rowcount
    if changed != 1:
        raise ReleaseError("conflict")


def stage(db, candidate: Candidate):
    if signer_pin() != candidate.signer_sha256:
        raise ReleaseError("signer_mismatch")
    state = channel(db)
    values = candidate.model_dump(exclude={"schema_version", "app", "platform", "channel", "package",
                                           "signature_verified", "launch_verified"})
    exists = db.get(MobileRelease, candidate.version_code)
    if exists is not None:
        if exists.candidate_fields != values:
            raise ReleaseError("immutable")
        return exists, False
    if candidate.version_code <= state.high_water:
        raise ReleaseError("downgrade")
    if len(db.scalars(select(MobileRelease.version_code).where(
        MobileRelease.status == "candidate",
    ).limit(MAX_RELEASES)).all()) >= MAX_RELEASES:
        raise ReleaseError("capacity")
    revision = state.revision
    _change(db, revision)
    row = MobileRelease(
        version_code=candidate.version_code, version_name=candidate.version_name,
        sha256=candidate.sha256, signer_sha256=candidate.signer_sha256,
        size_bytes=candidate.bytes, url=candidate.url, build_at=candidate.published_at,
        notes=candidate.notes, source_commit=candidate.source_commit, run_id=candidate.run_id,
        status="candidate",
    )
    db.add(row)
    audit(db, "stage", row.version_code, revision + 1, "ci", "verified")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ReleaseError("conflict") from None
    return row, True


def prepare_publish(db, revision, code):
    state = channel(db)
    if revision != state.revision:
        raise ReleaseError("conflict")
    row = db.get(MobileRelease, code)
    if row is None or row.status != "candidate":
        raise ReleaseError("invalid")
    if code <= state.high_water:
        raise ReleaseError("downgrade")
    if not row.pinned or not ingest_configured():
        raise ReleaseError("signer_mismatch")
    return row


def publish(db, revision, code, actor, verified_visibility: Visibility):
    row = prepare_publish(db, revision, code)
    state = channel(db)
    prior = state.active_code
    _change(db, revision, active_code=code, high_water=code)
    if prior is not None:
        old = db.get(MobileRelease, prior)
        if old is None or old.status != "published":
            raise ReleaseError("unavailable")
        old.status = "superseded"
    # Candidates below the published version are permanently obsolete.
    db.execute(update(MobileRelease).where(
        MobileRelease.status == "candidate", MobileRelease.version_code < code,
    ).values(status="superseded"))
    row.status = "published"
    row.published_at = row.asset_verified_at = utcnow()
    row.visibility = verified_visibility
    audit(db, "publish", code, revision + 1, actor, "published")
    db.commit()


def withdraw(db, revision, code, actor):
    state = channel(db)
    if revision != state.revision or state.active_code != code:
        raise ReleaseError("conflict")
    row = db.get(MobileRelease, code)
    if row is None or row.status != "published":
        raise ReleaseError("invalid")
    _change(db, revision, active_code=None)
    row.status = "withdrawn"
    audit(db, "withdraw", code, revision + 1, actor, "withdrawn")
    db.commit()


def abandon(db, revision, code, actor):
    state = channel(db)
    if revision != state.revision:
        raise ReleaseError("conflict")
    row = db.get(MobileRelease, code)
    if row is None or row.status != "candidate":
        raise ReleaseError("invalid")
    _change(db, revision)
    row.status = "withdrawn"
    audit(db, "discard", code, revision + 1, actor, "withdrawn")
    db.commit()


def public_offer(db):
    state = channel(db)
    if state.active_code is None:
        return None
    row = db.get(MobileRelease, state.active_code)
    if row is None or row.version_code != state.high_water:
        raise ReleaseError("unavailable")
    return row.manifest()


def _redirect_url(value):
    try:
        parsed = urlsplit(value or "")
        if (parsed.scheme != "https" or parsed.hostname not in ASSET_HOSTS
                or parsed.port not in (None, 443) or parsed.username or parsed.password
                or not parsed.path.startswith("/") or parsed.fragment
                or any(ord(c) < 33 or ord(c) > 126 for c in value)):
            raise ReleaseError("asset_unavailable")
    except (TypeError, ValueError):
        raise ReleaseError("asset_unavailable") from None
    return parsed


def _read_http(host, target, headers, limit, deadline, *, hash_body=False, allow_redirect=False):
    """No env proxies, redirects, cookies or raw upstream errors; direct verified TLS."""
    conn = HTTPSConnection(host, timeout=8)
    conn.set_debuglevel(0)
    try:
        conn.request("GET", target, headers={**headers, "Accept-Encoding": "identity", "User-Agent": "OmniFactory-MobileRelease/1"})
        with conn.getresponse() as response:
            if allow_redirect and response.status in {302, 303, 307, 308}:
                return ("redirect", _redirect_url(response.getheader("Location")), 0)
            if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
                raise ReleaseError("asset_unavailable")
            length = response.getheader("Content-Length")
            if length is not None and (not length.isdigit() or int(length) > limit):
                raise ReleaseError("asset_mismatch")
            digest = hashlib.sha256()
            out = bytearray()
            size = 0
            while True:
                if monotonic() >= deadline:
                    raise ReleaseError("asset_unavailable")
                chunk = response.read1(min(64 * 1024, limit + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ReleaseError("asset_mismatch")
                if hash_body:
                    digest.update(chunk)
                else:
                    out.extend(chunk)
            if length is not None and int(length) != size:
                raise ReleaseError("asset_mismatch")
            return ("body", digest.hexdigest() if hash_body else bytes(out), size)
    except (OSError, TransportError, ValueError):
        raise ReleaseError("asset_unavailable") from None
    finally:
        conn.close()


def verify_asset(release, visibility: Visibility):
    """Independently verify the byte digest of the exact CI-attested APK.

    The CI receipt (protected token + pinned signer) attests package/signature
    checks and real launch. This server is not itself a code-signing system.
    Private GitHub assets require dedicated read access and remain private.
    """
    tag, filename = safe_asset_url(release.url)
    deadline = monotonic() + 45
    api_headers = {"Accept": "application/vnd.github+json"}
    if visibility == "repository":
        credential = github_read_token(GITHUB_TOKEN_ENV)
        if not credential:
            raise ReleaseError("repo_token_missing")
        api_headers["Authorization"] = "Bearer " + credential
    elif visibility != "public":
        raise ReleaseError("invalid")
    _, raw, _ = _read_http(
        "api.github.com", f"/repos/{REPO}/releases/tags/{quote(tag, safe='')}",
        api_headers, 256 * 1024, deadline,
    )
    try:
        meta = json.loads(raw)
        if meta["tag_name"] != tag or meta["draft"] is not False or not isinstance(meta["assets"], list):
            raise ReleaseError("asset_unavailable")
        if meta.get("immutable") is not True:
            # Browser handoff cannot pin the bytes at install time; GitHub must
            # guarantee the published tag and assets cannot be substituted.
            raise ReleaseError("asset_mutable")
        matches = [asset for asset in meta["assets"]
                   if isinstance(asset, dict) and asset.get("name") == filename]
        if len(matches) != 1:
            raise ReleaseError("asset_unavailable")
        asset = matches[0]
        if (asset.get("browser_download_url") != release.url or asset.get("state") != "uploaded"
                or type(asset.get("id")) is not int or asset["id"] <= 0
                or type(asset.get("size")) is not int or asset["size"] != release.size_bytes):
            raise ReleaseError("asset_mismatch")
        if asset.get("digest") is not None and asset["digest"] != "sha256:" + release.sha256:
            raise ReleaseError("asset_mismatch")
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ReleaseError("asset_unavailable") from None
    # Resolve the exact tag (not a similarly named branch) to the CI commit.
    tag_ref = quote("refs/tags/" + tag, safe="")
    _, tag_sha, _ = _read_http(
        "api.github.com", f"/repos/{REPO}/commits/{tag_ref}",
        {**api_headers, "Accept": "application/vnd.github.sha"}, 128, deadline,
    )
    if not hmac.compare_digest(tag_sha.strip(), release.source_commit.encode("ascii")):
        raise ReleaseError("source_mismatch")
    if visibility == "repository":
        host = "api.github.com"
        target = f"/repos/{REPO}/releases/assets/{asset['id']}"
        headers = {**api_headers, "Accept": "application/octet-stream"}
    else:
        host = "github.com"
        target = urlsplit(release.url).path
        headers = {"Accept": "application/octet-stream"}
    kind, value, size = _read_http(
        host, target, headers, release.size_bytes, deadline, hash_body=True, allow_redirect=True,
    )
    if kind == "redirect":
        # Strip authorization on CDN request, even for a GitHub-signed URL.
        target = value.path + ("?" + value.query if value.query else "")
        kind, value, size = _read_http(
            value.hostname, target, {}, release.size_bytes, deadline, hash_body=True,
        )
    if kind != "body" or size != release.size_bytes or not hmac.compare_digest(value, release.sha256):
        raise ReleaseError("asset_mismatch")
