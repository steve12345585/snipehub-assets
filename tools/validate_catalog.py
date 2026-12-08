#!/usr/bin/env python3
"""Validate the SnipeHub catalog and runtime asset layout."""

from __future__ import annotations

import hashlib
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "catalog.toml"
NOTICES = ROOT / "launcher-announcements.toml"
RAW_BASE = "https://raw.githubusercontent.com/steve12345585/snipehub-assets"
ICON_BASE = f"{RAW_BASE}/main/app-icons"
NIGHTLY_ICON_BASE = f"{RAW_BASE}/main/nightly-icons"
SHOT_BASE = f"{RAW_BASE}/v1"
MAX_CATALOG_BYTES = 1 << 20
MAX_NOTICES_BYTES = 64 << 10
MAX_APPS = 64
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
NOTICE_ID = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
DATE_Z = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")

errors: list[str] = []


def error(message: str) -> None:
    errors.append(message)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_exact(path: Path, limit: int) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        error(f"{path.relative_to(ROOT)}: unreadable: {exc}")
        return b""
    if len(data) > limit:
        error(f"{path.relative_to(ROOT)}: exceeds {limit} bytes")
    if b"\r" in data:
        error(f"{path.relative_to(ROOT)}: contains CR bytes; catalog files must use LF endings")
    return data


def is_identifier(value: object) -> bool:
    return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))


def validate_png_reference(app_id: str, url: object, digest: object, directory: str, url_base: str, label: str) -> None:
    if not isinstance(digest, str) or not HEX64.fullmatch(digest):
        error(f"{app_id}: {label} digest is not a lowercase SHA-256 hex digest")
        return
    expected_url = f"{url_base}/{app_id}-{digest}.png"
    if url != expected_url:
        error(f"{app_id}: {label} URL must be {expected_url}")
    path = ROOT / directory / f"{app_id}-{digest}.png"
    if not path.is_file():
        error(f"{app_id}: missing {label} file {path.relative_to(ROOT)}")
    elif sha256(path) != digest:
        error(f"{app_id}: {label} file digest does not match catalog digest")
    elif path.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
        error(f"{app_id}: {label} file is not a PNG")


def validate_catalog() -> None:
    data = read_exact(CATALOG, MAX_CATALOG_BYTES)
    if not data:
        return
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        error(f"catalog.toml: invalid UTF-8 TOML: {exc}")
        return

    apps = document.get("apps")
    if not isinstance(apps, list) or not apps or len(apps) > MAX_APPS:
        error("catalog.toml: apps must be a non-empty list of at most 64 entries")
        return

    seen: set[str] = set()
    required_strings = ["id", "name", "tagline", "repo", "kind", "publisher", "startup_wm_class"]
    for index, app in enumerate(apps):
        label = f"apps[{index}]"
        if not isinstance(app, dict):
            error(f"{label}: entry is not a table")
            continue
        app_id = app.get("id", label)
        if not is_identifier(app_id):
            error(f"{label}: missing or invalid id")
            continue
        if app_id in seen:
            error(f"{app_id}: duplicate app id")
        seen.add(app_id)

        for key in required_strings:
            if not isinstance(app.get(key), str) or not app[key].strip():
                error(f"{app_id}: missing non-empty string field {key}")
        if app.get("kind") not in {"official", "community"}:
            error(f"{app_id}: kind must be official or community")
        for key in ("color", "ink_light", "ink_dark"):
            value = app.get(key)
            if not (isinstance(value, list) and len(value) == 3 and all(isinstance(x, int) and 0 <= x <= 255 for x in value)):
                error(f"{app_id}: {key} must contain three integer colour channels")
        categories = app.get("desktop_categories")
        if not (isinstance(categories, list) and len(categories) <= 16 and all(is_identifier(x) for x in categories)):
            error(f"{app_id}: desktop_categories must be at most 16 identifier strings")

        validate_png_reference(app_id, app.get("icon_url"), app.get("icon_sha256"), "app-icons", ICON_BASE, "icon")
        nightly_url = app.get("nightly_icon_url")
        nightly_sha = app.get("nightly_icon_sha256")
        if nightly_url is not None or nightly_sha is not None:
            validate_png_reference(app_id, nightly_url, nightly_sha, "nightly-icons", NIGHTLY_ICON_BASE, "nightly icon")

        details = app.get("details")
        if not isinstance(details, dict):
            error(f"{app_id}: missing details table")
            continue
        for key in ("headline", "about", "platforms"):
            if not isinstance(details.get(key), str) or not details[key].strip():
                error(f"{app_id}: details.{key} must be non-empty")
        features = details.get("features", [])
        shots = details.get("shots", [])
        if not isinstance(features, list) or len(features) > 16:
            error(f"{app_id}: details.features must be a list of at most 16 entries")
        else:
            for feature in features:
                if not isinstance(feature, dict) or not isinstance(feature.get("title"), str) or not isinstance(feature.get("text"), str):
                    error(f"{app_id}: every feature needs title and text strings")
        if not isinstance(shots, list) or len(shots) > 16:
            error(f"{app_id}: details.shots must be a list of at most 16 entries")
            continue
        shot_keys: set[str] = set()
        for shot in shots:
            if not isinstance(shot, dict) or not is_identifier(shot.get("key")) or not isinstance(shot.get("caption"), str):
                error(f"{app_id}: every shot needs a valid key and caption")
                continue
            key = shot["key"]
            if key in shot_keys:
                error(f"{app_id}: duplicate screenshot key {key}")
            shot_keys.add(key)
            expected_url = f"{SHOT_BASE}/{app_id}/{key}.jpg"
            if shot.get("url") != expected_url:
                error(f"{app_id}: screenshot {key} URL must be {expected_url}")
            path = ROOT / app_id / f"{key}.jpg"
            if not path.is_file():
                error(f"{app_id}: missing screenshot {path.relative_to(ROOT)}")
            elif not path.read_bytes().startswith(b"\xff\xd8\xff"):
                error(f"{app_id}: screenshot {path.relative_to(ROOT)} is not a JPEG")


def validate_notices() -> None:
    data = read_exact(NOTICES, MAX_NOTICES_BYTES)
    if not data:
        return
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        error(f"launcher-announcements.toml: invalid UTF-8 TOML: {exc}")
        return
    for kind in ("announcements", "alerts"):
        rows = document.get(kind, [])
        if not isinstance(rows, list) or len(rows) > 20:
            error(f"launcher-announcements.toml: {kind} must be a list of at most 20 rows")
            continue
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                error(f"launcher-announcements.toml: {kind} row is not a table")
                continue
            row_id = row.get("id")
            if not isinstance(row_id, str) or not NOTICE_ID.fullmatch(row_id):
                error(f"launcher-announcements.toml: {kind} row has an invalid id")
                continue
            if row_id in seen:
                error(f"launcher-announcements.toml: duplicate {kind} id {row_id}")
            seen.add(row_id)
            if not str(row.get("title", "")).strip() and not str(row.get("body", "")).strip():
                error(f"launcher-announcements.toml: notice {row_id} needs a title or body")
            link = row.get("link")
            if link is not None and not (isinstance(link, str) and link.startswith("https://")):
                error(f"launcher-announcements.toml: notice {row_id} link must use https")
            for key in ("published", "expires"):
                value = row.get(key)
                if value is not None and not (isinstance(value, str) and DATE_Z.fullmatch(value)):
                    error(f"launcher-announcements.toml: notice {row_id} {key} must be UTC RFC3339 seconds ending in Z")


validate_catalog()
validate_notices()

if errors:
    for message in errors:
        print(f"error: {message}", file=sys.stderr)
    sys.exit(1)
print("catalog and notices validated")
