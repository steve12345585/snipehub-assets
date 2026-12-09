# SnipeHub launcher assets

Canonical downstream metadata and runtime assets for SnipeHub: the base application catalog,
content-addressed application icons, Developer Build icons, versioned details-page screenshots,
and signed launcher notices.

This repository is downstream of [`storytold/craft-launcher-assets`](https://github.com/storytold/craft-launcher-assets).
Upstream authorship and asset provenance are preserved in the git history, `ATTRIBUTION.md`, and
`app-icons/ATTRIBUTION.md`. SnipeHub is maintained by Snipe Group Limited and is not an ArtCraft
product.

The migration is incomplete. While downstream SnipeCreate applications are being prepared, the
catalog still contains upstream and third-party application entries so existing installations can
be catalogued and managed. Their presence is compatibility metadata, not endorsement or ownership
of those projects.

## Trust model

SnipeHub verifies `catalog.toml` and `launcher-announcements.toml` before use. Verification uses
an Ed25519 detached signature in the adjacent `.sig` file, checked against the downstream public
key pinned into SnipeHub. The private key must never be committed here.

- Public key: `keys/launcher-catalog-public.pem`
- Signing secret expected by CI: `LAUNCHER_CATALOG_SIGNING_KEY`
- Secret format: base64-encoded PKCS#8 PEM Ed25519 private key
- Signed catalog: `published/launcher-catalog.toml`
- Catalog signature: `published/launcher-catalog.toml.sig`
- Signed notices: `published/launcher-announcements.toml`
- Notices signature: `published/launcher-announcements.toml.sig`

`launcher-announcements.toml` is intentionally empty until SnipeHub has a notice worth showing.
An empty notices file is valid and shows nothing.

## Temporary GitHub-hosted URLs

Until a Snipe-controlled static host is ready, the public runtime URLs use this repository through
GitHub's raw file service:

- catalog: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/main/published/launcher-catalog.toml`
- catalog signature: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/main/published/launcher-catalog.toml.sig`
- notices: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/main/published/launcher-announcements.toml`
- notices signature: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/main/published/launcher-announcements.toml.sig`
- application icons: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/main/app-icons/`
- Developer Build icons: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/main/nightly-icons/`
- screenshots: `https://raw.githubusercontent.com/steve12345585/snipehub-assets/<tag>/<app>/<key>.jpg`

The cryptographic signature, not the GitHub host, is the trust root. These URLs are nevertheless
temporary product infrastructure and should move to a Snipe-controlled static host before a final
release. The repository currently has to remain publicly readable because SnipeHub consumes these
raw URLs directly.

## Updating the catalog and icons

- Edit `catalog.toml` for catalog entries, metadata and descriptions. Do not edit generated
  release metadata in `published/launcher-catalog.toml`; it is reconciled from each repository's
  GitHub releases by `tools/enrich_release_metadata.py`.
- Store PNGs in `app-icons/<app-id>-<sha256>.png`, with the full lowercase SHA-256 digest of the
  file bytes. The catalog's `icon_url` must point to the matching raw repository URL and
  `icon_sha256` must contain that digest.
- Developer Build icons follow the same rule in `nightly-icons/`.
- Add attribution and any required licences in `app-icons/`. Leave previously published
  content-addressed icons available for cached catalogs.
- Run `python3 tools/test_enrich_release_metadata.py`, `python3 tools/test_validate_catalog.py` and `python3 tools/validate_catalog.py` before committing.

The GitHub Actions workflow validates the base catalog, reconciles release metadata from GitHub,
validates the enriched catalog, and then signs the publishable files. It verifies both signatures
against the committed public key and commits the result. The workflow also runs every six hours so
release metadata is reconciled even when the curated metadata does not change. Commits containing
only refreshed signed output do not start another signing cycle. It does not use or contact
ArtCraft Services.

Release metadata is accepted only when the selected release has a `SHA256SUMS.txt` inventory. The
reconciler embeds the checksum for every listed asset, plus the checksum of `SHA256SUMS.txt`
itself. Stable, prerelease and Developer Build channels are selected by semantic-version ordering,
not by publication order. If a stable or Developer Build release cannot be verified, that
application's release table is omitted rather than publishing unverifiable metadata. Missing entries
fall back to SnipeHub's ordinary GitHub release discovery instead of declaring a false negative.

Repeated reconciliation is deterministic apart from release changes and freshness timestamps. If the
release inventory is unchanged, existing timestamps are reused for up to twenty hours so verification
does not create meaningless repository churn. After that the timestamps are refreshed so launchers can
continue treating the signed catalog as fresh.

`SNIPEHUB_RELEASE_READ_TOKEN` is an optional repository secret for reading a private
`steve12345585/snipehub` repository during development. Without it, the workflow uses the ordinary
GitHub Actions token, which is enough for public application repositories but cannot enumerate a
private SnipeHub repository. Until SnipeHub is public or that secret exists, launcher release
metadata is omitted with a warning and application release metadata is still signed.

## Changing a picture

1. Add or replace JPEGs (1200 × 750 px, 8:5, no metadata, ideally under 150 KB; the launcher
   refuses anything over 2 MB or not a JPEG).
2. Update `ATTRIBUTION.md` in the same change.
3. Tag the result (`v2`, `v3`…) and bump `SCREENSHOTS_REV` in SnipeHub. Older launchers keep
   reading the tag they know, so a published tag must never change.

Every picture's licence is in `ATTRIBUTION.md`: the applications' UI is under each application's
own licence, and the artwork, photos and footage shown are public domain or were made with the
applications themselves.
