#!/usr/bin/env python3
"""Validate the SnipeHub catalog and runtime asset layout."""

from __future__ import annotations

import hashlib
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "catalog.toml"
NOTICES = ROOT / "launcher-announcements.toml"
RAW_BASE = "https://raw.githubusercontent.com/steve12345585/snipehub-assets"
ICON_BASE = f"{RAW_BASE}/main/app-icons"
NIGHTLY_ICON_BASE = f"{RAW_BASE}/main/nightly-icons"
SHOT_BASE = f"{RAW_BASE}/v1"
MAX_CATALOG_BYTES = 1 << 20
MAX_NOTICES_BYTES = 64 << 10
MAX_APPS = 64
MAX_RELEASE_ASSETS = 300
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
NOTICE_ID = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
DATE_Z = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
TAG_CHARS = re.compile(r"[A-Za-z0-9._+-]{1,64}\Z")
FILE_CHARS = re.compile(r"[A-Za-z0-9._+-]{1,200}\Z")
REPO_PART = re.compile(r"[A-Za-z0-9_.-]+\Z")
SEMVER = re.compile(
    r"^(?:artcraft-v|[vV])?"
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
CHANNELS = {"stable", "prerelease", "nightly"}

errors: list[str] = []


def error(message: str) -> None:
    errors.append(message)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def read_exact(path: Path, limit: int) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        error(f"{display_path(path)}: unreadable: {exc}")
        return b""
    if len(data) > limit:
        error(f"{display_path(path)}: exceeds {limit} bytes")
    if b"\r" in data:
        error(f"{display_path(path)}: contains CR bytes; catalog files must use LF endings")
    return data


def is_identifier(value: object) -> bool:
    return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))


def valid_repo(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parts = value.split("/")
    return len(parts) == 2 and all(part not in {"", ".", ".."} and REPO_PART.fullmatch(part) for part in parts)


def valid_tag(value: object) -> bool:
    return isinstance(value, str) and not value.startswith(".") and bool(TAG_CHARS.fullmatch(value))


def valid_file_name(value: object) -> bool:
    if not isinstance(value, str) or value.startswith(".") or value.endswith(".") or not FILE_CHARS.fullmatch(value):
        return False
    stem = value.split(".", 1)[0].upper()
    return stem not in {"CON", "PRN", "AUX", "NUL"} and not (
        len(stem) == 4 and ((stem.startswith("COM") and stem[3].isdigit()) or (stem.startswith("LPT") and stem[3].isdigit()))
    )


def parse_semver_tag(tag: str) -> tuple[tuple[str, ...], tuple[str, ...], str] | None:
    match = SEMVER.fullmatch(tag)
    if not match:
        return None
    pre = tuple(filter(None, (match.group(4) or "").split(".")))
    build = tuple(filter(None, (match.group(5) or "").split(".")))
    if any(part.isdigit() and len(part) > 1 and part.startswith("0") for part in pre):
        return None
    version = f"{int(match.group(1))}.{int(match.group(2))}.{int(match.group(3))}"
    if pre:
        version += "-" + ".".join(pre)
    if build:
        version += "+" + ".".join(build)
    return pre, build, version


def validate_release_table(label: str, repo: object, channel: str, release: object) -> None:
    if not isinstance(release, dict):
        error(f"{label}: {channel} release is not a table")
        return
    if not valid_repo(repo):
        error(f"{label}: invalid repository for release metadata")
        return
    tag = release.get("tag")
    if not valid_tag(tag):
        error(f"{label}: {channel} release has an invalid tag")
        return
    parsed = parse_semver_tag(tag)
    if parsed is None:
        error(f"{label}: {channel} release tag is not valid semantic versioning")
        return
    pre, _build, version = parsed
    if channel == "stable" and pre:
        error(f"{label}: stable release tag has a prerelease suffix")
    if channel == "prerelease" and (not pre or any(part.lower() == "nightly" for part in pre)):
        error(f"{label}: prerelease release tag must be a non-Nightly prerelease")
    if channel == "nightly":
        raw = tag[1:] if tag.startswith("v") else tag
        if raw != version or not pre or pre[0] != "nightly":
            error(f"{label}: nightly release tag is not canonical")
    if release.get("version") is not None and release.get("version") != version:
        error(f"{label}: {channel} version field does not match the tag")
    for key in ("published_at", "reconciled_at"):
        value = release.get(key)
        if value is not None and not (isinstance(value, str) and DATE_Z.fullmatch(value)):
            error(f"{label}: {channel} {key} must be UTC RFC3339 seconds ending in Z")
    html_url = release.get("html_url")
    expected_html = f"https://github.com/{repo}/releases/tag/{tag}"
    if html_url != expected_html:
        error(f"{label}: {channel} html_url must be {expected_html}")
    if release.get("prerelease") is not (channel != "stable"):
        error(f"{label}: {channel} prerelease flag does not match its channel")
    assets = release.get("assets")
    if not isinstance(assets, list) or not assets or len(assets) > MAX_RELEASE_ASSETS:
        error(f"{label}: {channel} assets must be a non-empty list of at most {MAX_RELEASE_ASSETS} entries")
        return
    seen: set[str] = set()
    for asset in assets:
        if not isinstance(asset, dict):
            error(f"{label}: {channel} asset row is not a table")
            continue
        name = asset.get("name")
        if not valid_file_name(name):
            error(f"{label}: {channel} asset has an invalid filename")
            continue
        if name in seen:
            error(f"{label}: {channel} duplicate asset {name}")
        seen.add(name)
        expected_url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
        if asset.get("download_url") != expected_url:
            error(f"{label}: {channel} asset {name} download_url must be {expected_url}")
        digest = asset.get("sha256")
        if digest is not None and not (isinstance(digest, str) and HEX64.fullmatch(digest)):
            error(f"{label}: {channel} asset {name} sha256 is not lowercase SHA-256 hex")
        size = asset.get("size_bytes")
        if size is not None and not (isinstance(size, int) and size > 0):
            error(f"{label}: {channel} asset {name} size_bytes must be a positive integer")


def validate_release_channels(label: str, repo: object, releases: object) -> None:
    if not isinstance(releases, dict):
        error(f"{label}: releases is not a table")
        return
    unknown = set(releases) - CHANNELS
    if unknown:
        error(f"{label}: unknown release channels {sorted(unknown)}")
    for channel in ("stable", "prerelease", "nightly"):
        if channel in releases:
            validate_release_table(label, repo, channel, releases[channel])


def validate_generated_release_metadata(document: dict, apps: list) -> None:
    generated_at = document.get("generated_at")
    launcher = document.get("launcher")
    has_release_metadata = launcher is not None or any(isinstance(app, dict) and "releases" in app for app in apps)
    if has_release_metadata and not (isinstance(generated_at, str) and DATE_Z.fullmatch(generated_at)):
        error("catalog.toml: generated_at must be UTC RFC3339 seconds ending in Z when release metadata is present")
    if launcher is not None:
        if not isinstance(launcher, dict):
            error("launcher: entry is not a table")
        elif "releases" in launcher:
            validate_release_channels("launcher", launcher.get("repo"), launcher.get("releases"))
    for app in apps:
        if isinstance(app, dict) and "releases" in app:
            validate_release_channels(str(app.get("id", "app")), app.get("repo"), app.get("releases"))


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

    validate_generated_release_metadata(document, apps)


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


def main() -> int:
    validate_catalog()
    validate_notices()
    if errors:
        for message in errors:
            print(f"error: {message}", file=sys.stderr)
        return 1
    print("catalog and notices validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
