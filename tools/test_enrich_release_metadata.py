#!/usr/bin/env python3
"""Unit tests for the independent SnipeHub release-metadata reconciler."""

from __future__ import annotations

import importlib.util
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "tools" / "enrich_release_metadata.py"
SPEC = importlib.util.spec_from_file_location("enrich_release_metadata", MODULE_PATH)
enrich = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = enrich
SPEC.loader.exec_module(enrich)


def release(tag: str, prerelease: bool = False, draft: bool = False) -> dict:
    return {
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": draft,
        "published_at": "2026-12-08T00:00:00Z",
        "html_url": f"https://github.com/example/project/releases/tag/{tag}",
        "assets": [],
    }


class SemverSelectionTests(unittest.TestCase):
    def test_stable_prerelease_and_nightly_channels_are_distinct(self) -> None:
        selected = enrich.select_channels(
            [
                release("v0.9.0"),
                release("v0.10.0-rc.2", prerelease=True),
                release("v0.10.0-nightly.20261208.1.1.gabcdef123456", prerelease=True),
                release("v0.11.0-nightly.20261208.1.1.gabcdef123456", prerelease=True, draft=True),
            ]
        )
        self.assertEqual(selected["stable"].tag, "v0.9.0")
        self.assertEqual(selected["prerelease"].tag, "v0.10.0-rc.2")
        self.assertEqual(selected["nightly"].tag, "v0.10.0-nightly.20261208.1.1.gabcdef123456")

    def test_semver_precedence_not_publication_order(self) -> None:
        selected = enrich.select_channels(
            [
                release("v0.9.9"),
                release("v0.10.0"),
                release("v0.2.0"),
            ]
        )
        self.assertEqual(selected["stable"].tag, "v0.10.0")

    def test_older_prerelease_is_omitted_when_stable_supersedes_it(self) -> None:
        selected = enrich.select_channels([release("v1.0.0"), release("v0.9.0-rc.1", prerelease=True)])
        self.assertEqual(selected["stable"].tag, "v1.0.0")
        self.assertNotIn("prerelease", selected)

    def test_nightly_must_be_canonical_and_not_draft(self) -> None:
        selected = enrich.select_channels(
            [
                release("v0.10.0-beta.1-nightly.1", prerelease=True),
                release("v0.10.0-nightly.20261208.1.1.gabcdef123456", prerelease=False),
            ]
        )
        self.assertNotIn("nightly", selected)

    def test_nightly_prefix_and_shape_must_match_core_canonical_rules(self) -> None:
        for tag in [
            "V0.10.0-nightly.20261208.1.1.gabcdef123456",
            "artcraft-v0.10.0-nightly.20261208.1.1.gabcdef123456",
            "v0.10.0-Nightly.20261208.1.1.gabcdef123456",
            "v0.10.0-nightly.20261208.01.1.gabcdef123456",
        ]:
            selected = enrich.select_channels([release(tag, prerelease=True)])
            self.assertNotIn("nightly", selected, tag)
        selected = enrich.select_channels([release("v0.10.0-nightly.20261208.1.1.gabcdef123456", prerelease=True)])
        self.assertEqual(selected["nightly"].tag, "v0.10.0-nightly.20261208.1.1.gabcdef123456")

    def test_invalid_semver_leading_zeroes_are_rejected(self) -> None:
        self.assertIsNone(enrich.parse_semver("v01.2.3"))
        self.assertIsNone(enrich.parse_semver("v1.2.3-rc.01"))
        self.assertIsNotNone(enrich.parse_semver("v1.2.3+build.01"))


class ChecksumTests(unittest.TestCase):
    def test_sha256sums_parser_accepts_binary_marker_and_rejects_unsafe_names(self) -> None:
        digest_a = "a" * 64
        digest_b = "b" * 64
        rows = enrich.parse_sha256sums(
            (
                f"{digest_a}  app-1.0-linux-x86_64.deb\n"
                f"{digest_b} *app-1.0-linux-x86_64.rpm\n"
                f"{'c' * 64}  ../outside\n"
            ).encode()
        )
        self.assertEqual(rows["app-1.0-linux-x86_64.deb"], digest_a)
        self.assertEqual(rows["app-1.0-linux-x86_64.rpm"], digest_b)
        self.assertNotIn("../outside", rows)


class TomlSerializationTests(unittest.TestCase):
    def test_base_catalog_round_trips_through_generated_serializer(self) -> None:
        source = tomllib.loads((ROOT / "catalog.toml").read_text(encoding="utf-8"))
        document = {"generated_at": "2026-12-08T00:00:00Z", "apps": source["apps"][:2]}
        text = enrich.dump_toml(document)
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["apps"], source["apps"][:2])
        self.assertEqual(parsed["generated_at"], "2026-12-08T00:00:00Z")

    def test_release_tables_attach_to_their_own_app(self) -> None:
        source = tomllib.loads((ROOT / "catalog.toml").read_text(encoding="utf-8"))
        first = dict(source["apps"][0])
        second = dict(source["apps"][1])
        first["releases"] = {
            "stable": {
                "tag": "v1.2.3",
                "html_url": "https://github.com/example/project/releases/tag/v1.2.3",
                "prerelease": False,
                "assets": [
                    {
                        "name": "project-1.2.3-linux-x86_64.deb",
                        "download_url": "https://github.com/example/project/releases/download/v1.2.3/project-1.2.3-linux-x86_64.deb",
                        "sha256": "a" * 64,
                    }
                ],
            }
        }
        text = enrich.dump_toml({"generated_at": "2026-12-08T00:00:00Z", "apps": [first, second]})
        parsed = tomllib.loads(text)
        self.assertIn("releases", parsed["apps"][0])
        self.assertNotIn("releases", parsed["apps"][1])
        asset = parsed["apps"][0]["releases"]["stable"]["assets"][0]
        self.assertEqual(asset["sha256"], "a" * 64)



def timestamped_enriched(generated_at: str, reconciled_at: str, digest: str = "a" * 64) -> dict:
    return {
        "generated_at": generated_at,
        "apps": [
            {
                "id": "project",
                "repo": "example/project",
                "releases": {
                    "stable": {
                        "tag": "v1.2.3",
                        "html_url": "https://github.com/example/project/releases/tag/v1.2.3",
                        "prerelease": False,
                        "reconciled_at": reconciled_at,
                        "assets": [
                            {
                                "name": "project-1.2.3-linux-x86_64.deb",
                                "download_url": "https://github.com/example/project/releases/download/v1.2.3/project-1.2.3-linux-x86_64.deb",
                                "sha256": digest,
                            }
                        ],
                    }
                },
            }
        ],
    }


class TimestampStabilityTests(unittest.TestCase):
    def test_unchanged_metadata_reuses_fresh_timestamps(self) -> None:
        old = timestamped_enriched("2026-12-08T00:00:00Z", "2026-12-08T00:00:00Z")
        new = timestamped_enriched("2026-12-08T06:00:00Z", "2026-12-08T06:00:00Z")
        result = enrich.stable_or_refreshed_output(new, enrich.dump_toml(old))
        self.assertEqual(result, old)

    def test_unchanged_metadata_refreshes_stale_timestamps(self) -> None:
        old = timestamped_enriched("2026-12-07T00:00:00Z", "2026-12-07T00:00:00Z")
        new = timestamped_enriched("2026-12-08T06:00:00Z", "2026-12-08T06:00:00Z")
        result = enrich.stable_or_refreshed_output(new, enrich.dump_toml(old))
        self.assertEqual(result, new)

    def test_changed_metadata_refreshes_even_when_timestamps_are_fresh(self) -> None:
        old = timestamped_enriched("2026-12-08T00:00:00Z", "2026-12-08T00:00:00Z")
        new = timestamped_enriched("2026-12-08T06:00:00Z", "2026-12-08T06:00:00Z", digest="b" * 64)
        result = enrich.stable_or_refreshed_output(new, enrich.dump_toml(old))
        self.assertEqual(result, new)


if __name__ == "__main__":
    unittest.main()
