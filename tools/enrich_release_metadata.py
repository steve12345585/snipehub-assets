#!/usr/bin/env python3
"""Reconcile GitHub release metadata into the publishable SnipeHub catalog.

This is an independent downstream implementation. It reads the curated base catalog,
enumerates each catalogued repository's GitHub releases, verifies the release checksum
inventory, and writes the enriched TOML document that SnipeHub consumes after signature
verification.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

MAX_CATALOG_BYTES = 1 << 20
MAX_SUMS_BYTES = 1 << 20
MAX_RELEASES_PAGES = 3
TIMESTAMP_REFRESH_SECONDS = 20 * 3600
FETCH_TIMEOUT_SECONDS = 15
FETCH_ATTEMPTS = 3
FETCH_CONCURRENCY = 6
LAUNCHER_ID = "snipe-hub"
LAUNCHER_NAME = "SnipeHub"
LAUNCHER_REPO = "steve12345585/snipehub"
USER_AGENT = "snipehub-catalog-reconciliation/1.0"


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Do not forward GitHub credentials to a different redirect host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            old_host = urllib.parse.urlsplit(req.full_url).netloc.lower()
            new_host = urllib.parse.urlsplit(redirected.full_url).netloc.lower()
            if old_host != new_host:
                redirected.remove_header("Authorization")
        return redirected


URL_OPENER = urllib.request.build_opener(SafeRedirectHandler())

TAG_CHARS = re.compile(r"[A-Za-z0-9._+-]+\Z")
FILE_CHARS = re.compile(r"[A-Za-z0-9._+-]+\Z")
REPO_PART = re.compile(r"[A-Za-z0-9_.-]+\Z")
SEMVER = re.compile(
    r"^(?:artcraft-v|[vV])?"
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


class ReconcileError(Exception):
    pass


class ChannelUnusable(ReconcileError):
    pass


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    pre: tuple[str, ...]
    build: tuple[str, ...]

    def compare_precedence(self, other: "SemVer") -> int:
        left = (self.major, self.minor, self.patch)
        right = (other.major, other.minor, other.patch)
        if left != right:
            return -1 if left < right else 1
        if not self.pre and not other.pre:
            return 0
        if not self.pre:
            return 1
        if not other.pre:
            return -1
        for a, b in zip(self.pre, other.pre):
            if a == b:
                continue
            a_numeric = a.isdigit()
            b_numeric = b.isdigit()
            if a_numeric and b_numeric:
                return -1 if int(a) < int(b) else 1
            if a_numeric:
                return -1
            if b_numeric:
                return 1
            return -1 if a < b else 1
        if len(self.pre) == len(other.pre):
            return 0
        return -1 if len(self.pre) < len(other.pre) else 1

    def version_text(self) -> str:
        core = f"{self.major}.{self.minor}.{self.patch}"
        if self.pre:
            core += "-" + ".".join(self.pre)
        if self.build:
            core += "+" + ".".join(self.build)
        return core


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    prerelease: bool
    published_at: str
    html_url: str
    assets: tuple[dict, ...]
    version: SemVer


def valid_tag(tag: object) -> bool:
    return isinstance(tag, str) and 0 < len(tag) <= 64 and not tag.startswith(".") and bool(TAG_CHARS.fullmatch(tag))


def valid_file_name(name: object) -> bool:
    if not isinstance(name, str) or not name or len(name) > 200 or name.startswith(".") or name.endswith("."):
        return False
    if not FILE_CHARS.fullmatch(name):
        return False
    stem = name.split(".", 1)[0].upper()
    return stem not in {"CON", "PRN", "AUX", "NUL"} and not (
        len(stem) == 4 and ((stem.startswith("COM") and stem[3].isdigit()) or (stem.startswith("LPT") and stem[3].isdigit()))
    )


def valid_repo(repo: object) -> bool:
    if not isinstance(repo, str):
        return False
    parts = repo.split("/")
    return len(parts) == 2 and all(part not in {"", ".", ".."} and REPO_PART.fullmatch(part) for part in parts)


def parse_semver(tag: object) -> SemVer | None:
    if not isinstance(tag, str) or len(tag) > 64:
        return None
    match = SEMVER.fullmatch(tag)
    if not match:
        return None
    pre = tuple(filter(None, (match.group(4) or "").split(".")))
    build = tuple(filter(None, (match.group(5) or "").split(".")))
    if (match.group(4) and len(pre) != len(match.group(4).split("."))) or (
        match.group(5) and len(build) != len(match.group(5).split("."))
    ):
        return None
    if any(part.isdigit() and len(part) > 1 and part.startswith("0") for part in pre):
        return None
    return SemVer(int(match.group(1)), int(match.group(2)), int(match.group(3)), pre, build)


def is_canonical_nightly(tag: str, version: SemVer) -> bool:
    raw = tag[1:] if tag.startswith("v") else tag
    return raw == version.version_text() and bool(version.pre) and version.pre[0] == "nightly"


def release_info(row: dict) -> ReleaseInfo | None:
    if row.get("draft") is True:
        return None
    version = parse_semver(row.get("tag_name"))
    if version is None or not valid_tag(row.get("tag_name")):
        return None
    assets = row.get("assets")
    return ReleaseInfo(
        tag=row["tag_name"],
        prerelease=row.get("prerelease") is True,
        published_at=row.get("published_at") or row.get("created_at") or "",
        html_url=row.get("html_url") or "",
        assets=tuple(assets) if isinstance(assets, list) else (),
        version=version,
    )


def choose_best(candidates: Iterable[ReleaseInfo]) -> ReleaseInfo | None:
    best: ReleaseInfo | None = None
    for candidate in candidates:
        if best is None:
            best = candidate
            continue
        order = candidate.version.compare_precedence(best.version)
        if order > 0 or (order == 0 and candidate.tag < best.tag):
            best = candidate
    return best


def select_channels(releases: Iterable[dict]) -> dict[str, ReleaseInfo]:
    parsed = [info for row in releases if (info := release_info(row)) is not None]
    stable = choose_best(info for info in parsed if not info.prerelease and not info.version.pre)
    prerelease = choose_best(
        info
        for info in parsed
        if info.version.pre and not any(part.lower() == "nightly" for part in info.version.pre)
    )
    nightly = choose_best(info for info in parsed if info.prerelease and is_canonical_nightly(info.tag, info.version))
    result: dict[str, ReleaseInfo] = {}
    if stable:
        result["stable"] = stable
    if prerelease and not (stable and prerelease.version.compare_precedence(stable.version) <= 0):
        result["prerelease"] = prerelease
    if nightly:
        result["nightly"] = nightly
    return result


def github_request_json(url: str, token: str | None) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with URL_OPENER.open(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ReconcileError(f"GitHub API HTTP {exc.code}") from exc
    except (OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise ReconcileError(f"GitHub API request failed: {exc}") from exc


def list_releases(repo: str, token: str | None, max_pages: int) -> list[dict]:
    rows: list[dict] = []
    for page in range(1, max_pages + 1):
        url = f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}"
        data = github_request_json(url, token)
        if not isinstance(data, list):
            raise ReconcileError("GitHub API returned a non-list release response")
        rows.extend(row for row in data if isinstance(row, dict))
        if len(data) < 100:
            break
    return rows


def fetch_bytes(url: str, limit: int, attempts: int = FETCH_ATTEMPTS, token: str | None = None) -> bytes | None:
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if url.startswith("https://api.github.com/"):
        headers["Accept"] = "application/octet-stream"
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(url, headers=headers)
        try:
            with URL_OPENER.open(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ReconcileError(f"download exceeds {limit} bytes")
                return data
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            last_error = exc
        except (OSError, TimeoutError) as exc:
            last_error = exc
        if attempt < attempts:
            time.sleep(0.5 * attempt)
    raise ReconcileError(f"download failed: {last_error}")


def parse_sha256sums(data: bytes) -> dict[str, str]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ChannelUnusable("SHA256SUMS.txt is not UTF-8") from exc
    result: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+)", line)
        if not match:
            continue
        digest = match.group(1).lower()
        name = match.group(2).strip()
        if valid_file_name(name):
            result[name] = digest
    if not result:
        raise ChannelUnusable("SHA256SUMS.txt contains no usable asset rows")
    return result


def expected_download_url(repo: str, tag: str, name: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}/{name}"


def build_release(repo: str, channel: str, release: ReleaseInfo, reconciled_at: str, token: str | None) -> dict:
    sums_url = expected_download_url(repo, release.tag, "SHA256SUMS.txt")
    api_assets: dict[str, dict] = {}
    for row in release.assets:
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            api_assets[row["name"]] = row
    sums_api_url = api_assets.get("SHA256SUMS.txt", {}).get("url")
    sums_bytes = fetch_bytes(sums_url, MAX_SUMS_BYTES, token=token)
    if sums_bytes is None and token and isinstance(sums_api_url, str) and sums_api_url.startswith("https://api.github.com/"):
        sums_bytes = fetch_bytes(sums_api_url, MAX_SUMS_BYTES, token=token)
    if sums_bytes is None:
        raise ChannelUnusable(f"{channel} release {release.tag} has no SHA256SUMS.txt")
    sums = parse_sha256sums(sums_bytes)

    assets: list[dict] = []
    for name in sorted(sums):
        digest = sums[name]
        api = api_assets.get(name, {})
        api_digest = api.get("digest")
        if isinstance(api_digest, str) and api_digest.startswith("sha256:") and api_digest[7:].lower() != digest:
            raise ChannelUnusable(f"GitHub asset digest disagrees with SHA256SUMS.txt for {name}")
        item = {
            "name": name,
            "download_url": expected_download_url(repo, release.tag, name),
            "sha256": digest,
        }
        size = api.get("size")
        if isinstance(size, int) and size > 0:
            item["size_bytes"] = size
        assets.append(item)

    assets.append(
        {
            "name": "SHA256SUMS.txt",
            "size_bytes": len(sums_bytes),
            "download_url": sums_url,
            "sha256": hashlib.sha256(sums_bytes).hexdigest(),
        }
    )
    assets.sort(key=lambda item: item["name"])

    html_url = f"https://github.com/{repo}/releases/tag/{release.tag}"
    return {
        "tag": release.tag,
        "version": release.version.version_text(),
        "html_url": html_url,
        "prerelease": channel != "stable",
        **({"published_at": release.published_at} if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", release.published_at) else {}),
        "reconciled_at": reconciled_at,
        "assets": assets,
    }


def reconcile_repo(repo: str, token: str | None, max_pages: int, reconciled_at: str) -> tuple[dict | None, str | None]:
    if not valid_repo(repo):
        return None, "invalid repository name"
    try:
        rows = list_releases(repo, token, max_pages)
    except ReconcileError as exc:
        return None, f"release enumeration failed: {exc}"
    selected = select_channels(rows)
    if not selected:
        return None, None

    channels: dict[str, dict] = {}
    if release := selected.get("stable"):
        try:
            channels["stable"] = build_release(repo, "stable", release, reconciled_at, token)
        except (ReconcileError, ChannelUnusable) as exc:
            return None, f"stable release {release.tag} could not be verified: {exc}"
    if release := selected.get("prerelease"):
        try:
            channels["prerelease"] = build_release(repo, "prerelease", release, reconciled_at, token)
        except (ReconcileError, ChannelUnusable):
            # A missing beta/RC channel merely leaves Stable as the pre-release answer.
            pass
    if release := selected.get("nightly"):
        try:
            channels["nightly"] = build_release(repo, "nightly", release, reconciled_at, token)
        except (ReconcileError, ChannelUnusable) as exc:
            # Publishing Stable while silently omitting an uncertain Nightly would be read as
            # an explicit declaration that no Nightly exists. Omit the whole app instead.
            return None, f"nightly release {release.tag} could not be verified: {exc}"
    return (channels or None), None


def toml_string(value: str) -> str:
    out = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def toml_value(value: object) -> str:
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    raise TypeError(f"unsupported TOML value type: {type(value).__name__}")


def is_table_array(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)


def dump_table(table: dict, path: list[str], lines: list[str], header: str | None = None) -> None:
    if header is not None:
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(header)
    scalar_items = [(key, value) for key, value in table.items() if not isinstance(value, dict) and not is_table_array(value)]
    child_items = [(key, value) for key, value in table.items() if isinstance(value, dict) or is_table_array(value)]
    for key, value in scalar_items:
        lines.append(f"{key} = {toml_value(value)}")
    for key, value in child_items:
        child_path = path + [key]
        joined = ".".join(child_path)
        if isinstance(value, dict):
            dump_table(value, child_path, lines, f"[{joined}]")
        else:
            for item in value:
                dump_table(item, child_path, lines, f"[[{joined}]]")


def dump_toml(document: dict) -> str:
    lines: list[str] = []
    dump_table(document, [], lines)
    return "\n".join(lines).strip() + "\n"


def reconcile_targets(targets: list[tuple[str, str]], token: str | None, max_pages: int, reconciled_at: str) -> tuple[dict[str, dict], dict[str, str]]:
    found: dict[str, dict] = {}
    warnings: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=min(FETCH_CONCURRENCY, len(targets) or 1)) as executor:
        results = list(executor.map(lambda item: (item[0], item[1], *reconcile_repo(item[1], token, max_pages, reconciled_at)), targets))
    for key, _repo, channels, warning in results:
        if channels:
            found[key] = channels
        if warning:
            warnings[key] = warning
    return found, warnings


def parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def without_reconciliation_times(value: object) -> object:
    if isinstance(value, dict):
        return {key: without_reconciliation_times(item) for key, item in value.items() if key not in {"generated_at", "reconciled_at"}}
    if isinstance(value, list):
        return [without_reconciliation_times(item) for item in value]
    return value


def reuse_reconciliation_times(new: object, old: object) -> object:
    if isinstance(new, dict) and isinstance(old, dict):
        result = {}
        for key, value in new.items():
            if key in {"generated_at", "reconciled_at"} and isinstance(value, str) and isinstance(old.get(key), str):
                result[key] = old[key]
            elif key in old:
                result[key] = reuse_reconciliation_times(value, old[key])
            else:
                result[key] = value
        return result
    if isinstance(new, list) and isinstance(old, list) and len(new) == len(old):
        return [reuse_reconciliation_times(item, old_item) for item, old_item in zip(new, old)]
    return new


def stable_or_refreshed_output(enriched: dict, existing_text: str | None) -> dict:
    """Reuse timestamps for unchanged metadata until a refresh is needed for freshness."""
    if existing_text is None:
        return enriched
    try:
        existing = tomllib.loads(existing_text)
    except tomllib.TOMLDecodeError:
        return enriched
    if without_reconciliation_times(existing) != without_reconciliation_times(enriched):
        return enriched
    previous_time = parse_timestamp(existing.get("generated_at"))
    current_time = parse_timestamp(enriched.get("generated_at"))
    if previous_time is None or current_time is None:
        return enriched
    age = (current_time - previous_time).total_seconds()
    if 0 <= age < TIMESTAMP_REFRESH_SECONDS:
        return reuse_reconciliation_times(enriched, existing)
    return enriched

def enrich_catalog(document: dict, token: str | None, max_pages: int = MAX_RELEASES_PAGES, reconciled_at: str | None = None) -> tuple[dict, dict[str, str]]:
    now = reconciled_at or datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    apps = copy.deepcopy(document.get("apps"))
    if not isinstance(apps, list) or not all(isinstance(app, dict) for app in apps):
        raise ReconcileError("catalog has no valid apps array")

    targets = [("launcher", LAUNCHER_REPO)]
    app_index: dict[str, dict] = {}
    for index, app in enumerate(apps):
        key = str(app.get("id") or f"app:{index}")
        app_index[key] = app
        repo = app.get("repo")
        if valid_repo(repo):
            targets.append((key, repo))

    reconciled, warnings = reconcile_targets(targets, token, max_pages, now)
    output: dict = {"generated_at": now}
    if launcher := reconciled.get("launcher"):
        output["launcher"] = {
            "id": LAUNCHER_ID,
            "name": LAUNCHER_NAME,
            "repo": LAUNCHER_REPO,
            "releases": launcher,
        }
    for key, app in app_index.items():
        if channels := reconciled.get(key):
            app["releases"] = channels
    output["apps"] = apps
    return output, warnings


def write_enriched_catalog(source: Path, destination: Path, token: str | None, max_pages: int) -> tuple[int, dict[str, str]]:
    try:
        document = tomllib.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ReconcileError(f"unable to read base catalog: {exc}") from exc
    enriched, warnings = enrich_catalog(document, token, max_pages)
    try:
        existing_text = destination.read_text(encoding="utf-8") if destination.exists() else None
    except OSError:
        existing_text = None
    enriched = stable_or_refreshed_output(enriched, existing_text)
    text = "# Generated release metadata. Edit catalog.toml, not this file.\n" + dump_toml(enriched)
    size = len(text.encode("utf-8"))
    if size > MAX_CATALOG_BYTES:
        raise ReconcileError(f"generated catalog is {size} bytes, exceeding {MAX_CATALOG_BYTES}")
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ReconcileError(f"generated invalid TOML: {exc}") from exc
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, destination)
    return size, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", nargs="?", default="catalog.toml", type=Path)
    parser.add_argument("output", nargs="?", default=Path("published/launcher-catalog.toml"), type=Path)
    parser.add_argument("--pages", type=int, default=MAX_RELEASES_PAGES, help="maximum GitHub release pages per repository")
    parser.add_argument("--allow-empty", action="store_true", help="allow a catalog with no release metadata")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or None
    try:
        size, warnings = write_enriched_catalog(args.catalog, args.output, token, max(1, args.pages))
    except ReconcileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for key, warning in sorted(warnings.items()):
        print(f"warning: {key}: {warning}", file=sys.stderr)
    release_tables = 0
    try:
        parsed = tomllib.loads(args.output.read_text(encoding="utf-8"))
        release_tables = sum(1 for app in parsed.get("apps", []) if isinstance(app, dict) and app.get("releases"))
        if isinstance(parsed.get("launcher"), dict) and parsed["launcher"].get("releases"):
            release_tables += 1
    except Exception:
        pass
    if release_tables == 0 and not args.allow_empty:
        print("error: no repositories produced verified release metadata; use --allow-empty only for fixture tests", file=sys.stderr)
        return 1
    print(f"generated {args.output} ({size} bytes, {release_tables} release-bearing entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
