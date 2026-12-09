#!/usr/bin/env python3
"""Unit tests for release-metadata checks in the catalog validator."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "tools" / "validate_catalog.py"
SPEC = importlib.util.spec_from_file_location("validate_catalog", MODULE_PATH)
validator = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = validator
SPEC.loader.exec_module(validator)


def release(tag: str) -> dict:
    return {
        "tag": tag,
        "version": tag[1:] if tag.startswith("v") else tag,
        "html_url": f"https://github.com/example/project/releases/tag/{tag}",
        "prerelease": True,
        "reconciled_at": "2026-12-09T00:00:00Z",
        "assets": [
            {
                "name": "project-linux-x86_64.deb",
                "download_url": f"https://github.com/example/project/releases/download/{tag}/project-linux-x86_64.deb",
                "sha256": "a" * 64,
                "size_bytes": 123,
            }
        ],
    }


class ReleaseTableValidationTests(unittest.TestCase):
    def validate(self, channel: str, row: dict) -> list[str]:
        validator.errors.clear()
        validator.validate_release_table("project", "example/project", channel, row)
        return list(validator.errors)

    def test_canonical_nightly_is_accepted(self) -> None:
        row = release("v1.2.3-nightly.20261208.1.1.gabcdef123456")
        self.assertEqual(self.validate("nightly", row), [])

    def test_noncanonical_nightly_is_rejected(self) -> None:
        for tag in [
            "V1.2.3-nightly.20261208.1.1.gabcdef123456",
            "artcraft-v1.2.3-nightly.20261208.1.1.gabcdef123456",
            "v1.2.3-beta.nightly",
            "v1.2.3-nightly.20261208.01.1.gabcdef123456",
        ]:
            row = release(tag)
            row["version"] = tag
            errors = self.validate("nightly", row)
            self.assertTrue(any("canonical" in message or "semantic" in message or "version field" in message for message in errors), (tag, errors))

    def test_stable_cannot_have_a_prerelease_suffix(self) -> None:
        row = release("v1.2.3-rc.1")
        row["prerelease"] = False
        errors = self.validate("stable", row)
        self.assertTrue(any("prerelease suffix" in message for message in errors))

    def test_prerelease_channel_rejects_nightly(self) -> None:
        row = release("v1.2.3-nightly.20261208.1.1.gabcdef123456")
        errors = self.validate("prerelease", row)
        self.assertTrue(any("non-Nightly" in message for message in errors))

    def test_leading_zero_semver_is_rejected(self) -> None:
        self.assertIsNone(validator.parse_semver_tag("v01.2.3"))
        self.assertIsNone(validator.parse_semver_tag("v1.2.3-rc.01"))
        self.assertIsNotNone(validator.parse_semver_tag("v1.2.3+build.01"))


if __name__ == "__main__":
    unittest.main()
