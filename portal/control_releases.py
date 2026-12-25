"""Private Control release authority, isolated from GEN-OS records and pins."""
from __future__ import annotations

import hmac
import json
import os
import re
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import BigInteger, DateTime, Integer, String, Text, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.mobile_releases import (
    MobileReleaseChannel,
    ReleaseError,
    _read_http,
    github_read_token,
)
from portal.models import utcnow

APP = "omni-control"
PACKAGE = "ua.omnifactory.control.mobile"
REPO = "BondarevEugene/OmniFactory-Control-Releases"
REPO_URL = "https://github.com/" + REPO
MANIFEST_PATH = "/api/control-mobile/v1/release"
SOURCE_REPO_URL = "https://github.com/BondarevEugene/Personal_Web_Spase"
INGEST_PATH = "/api/mobile-release-studio/v1/omni-control/android/candidates"
TOKEN_ENV = "OMNI_CONTROL_RELEASE_INGEST_TOKEN"
PIN_ENV = "OMNI_CONTROL_ANDROID_SIGNER_SHA256"
GITHUB_TOKEN_ENV = "OMNI_MOBILE_CONTROL_GITHUB_READ_TOKEN"
MAX_APK_BYTES = 100 * 1024 * 1024
MAX_BODY = 8 * 1024
MAX_RELEASES = 100
MAX_ACTIONS = 60
MAX_VERSION = 2_100_000_000
MAX_REVISION = 2**53 - 1
SHA_RE = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,128}\Z", re.ASCII)
URL_RE = re.compile(
    rf"{re.escape(REPO_URL)}/releases/download/(control-android-c[1-9][0-9]{{0,9}})/(OmniFactory-Control\.apk)\Z",
    re.ASCII,
)
Code = Annotated[int, Field(ge=1, le=MAX_VERSION)]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$", min_length=64, max_length=64)]
Visibility = Literal["repository"]


def signer_pin() -> str | None:
    value = os.getenv(PIN_ENV, "").strip().lower()
    return value if SHA_RE.fullmatch(value) else None


def ingest_configured() -> bool:
    return bool(signer_pin() and TOKEN_RE.fullmatch(os.getenv(TOKEN_ENV, "")))


def authorize_ingest(header: str) -> bool:
    return bool(ingest_configured() and hmac.compare_digest(
        header.encode(), ("Bearer " + os.environ[TOKEN_ENV]).encode(),
    ))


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
    app: Literal["omni-control"]
    platform: Literal["android"]
    channel: Literal["stable"]
    package: Literal["ua.omnifactory.control.mobile"]
    version_code: Code
    version_name: str = Field(min_length=1, max_length=40, pattern=r"^[0-9][0-9A-Za-z._+-]*$")
    sha256: Hash
    signer_sha256: Hash
    bytes: int = Field(ge=1, le=MAX_APK_BYTES)
    url: str = Field(max_length=320)
    published_at: str = Field(max_length=40)
    notes: str = Field(max_length=1000)
    source_commit: str = Field(min_length=40, max_length=40, pattern=r"^[a-f0-9]{40}$")
    release_commit: str = Field(min_length=40, max_length=40, pattern=r"^[a-f0-9]{40}$")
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
            raise ValueError("canonical private Control release APK URL required") from None
        return value

    @model_validator(mode="after")
    def tag_matches_code(self):
        if safe_asset_url(self.url)[0] != f"control-android-c{self.version_code}":
            raise ValueError("tag must match versionCode")
        return self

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


class MobileRelease(Base):
    __tablename__ = "portal_control_releases"
    version_code: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_name: Mapped[str] = mapped_column(String(40), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signer_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[str] = mapped_column(String(320), nullable=False)
    build_at: Mapped[str] = mapped_column(String(40), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    source_commit: Mapped[str] = mapped_column(String(40), nullable=False)
    release_commit: Mapped[str] = mapped_column(String(40), nullable=False)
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
            "source_commit": self.source_commit, "release_commit": self.release_commit, "run_id": self.run_id,
        }

    @property
    def pipeline_url(self):
        return REPO_URL + "/actions/runs/" + str(self.run_id)

    @property
    def commit_url(self):
        return SOURCE_REPO_URL + "/commit/" + self.source_commit

    @property
    def release_commit_url(self):
        return REPO_URL + "/commit/" + self.release_commit

    @property
    def pinned(self):
        return signer_pin() == self.signer_sha256

    def manifest(self):
        if (self.status != "published" or not self.published_at or not self.asset_verified_at
                or not self.pinned or self.visibility != "repository"):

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
    __tablename__ = "portal_control_release_audit"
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
        notes=candidate.notes, source_commit=candidate.source_commit, release_commit=candidate.release_commit,
        run_id=candidate.run_id,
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
    if verified_visibility != "repository":
        raise ReleaseError("invalid")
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


def private_offer(db):
    state = channel(db)
    if state.active_code is None:
        return None
    row = db.get(MobileRelease, state.active_code)
    if row is None or row.version_code != state.high_water:
        raise ReleaseError("unavailable")
    return row.manifest()


def verify_asset(release, visibility: Visibility):
    """Independently verify the byte digest of the exact CI-attested APK.

    The CI receipt (protected token + pinned signer) attests package/signature
    checks and real launch. This server is not itself a code-signing system.
    Private GitHub assets require dedicated read access and remain private.
    """
    tag, filename = safe_asset_url(release.url)
    deadline = monotonic() + 45
    api_headers = {"Accept": "application/vnd.github+json"}
    if visibility != "repository":
        raise ReleaseError("invalid")
    credential = github_read_token(GITHUB_TOKEN_ENV)
    if not credential:
        raise ReleaseError("repo_token_missing")
    api_headers["Authorization"] = "Bearer " + credential
    # The closed delivery repository must remain private.
    _, repo_raw, _ = _read_http(
        "api.github.com", f"/repos/{REPO}", api_headers, 64 * 1024, deadline,
    )
    try:
        repo = json.loads(repo_raw)
        if repo.get("private") is not True or repo.get("full_name") != REPO:
            raise ReleaseError("repo_not_private")
    except (AttributeError, ValueError, RecursionError):
        raise ReleaseError("asset_unavailable") from None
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
    if not hmac.compare_digest(tag_sha.strip(), release.release_commit.encode("ascii")):
        raise ReleaseError("source_mismatch")
    host = "api.github.com"
    target = f"/repos/{REPO}/releases/assets/{asset['id']}"
    headers = {**api_headers, "Accept": "application/octet-stream"}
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
