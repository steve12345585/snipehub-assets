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
release. While this repository remains private, the raw URLs are not anonymously reachable;
development builds must use SnipeHub's `SNIPE_HUB_CATALOG_DIR` override or wait until the
repository or an equivalent published artifact is publicly readable.

## Updating the catalog and icons

- Edit `catalog.toml` for catalog entries, metadata and descriptions. Release-channel metadata is
  intentionally not maintained here yet; SnipeHub currently falls back to the approved GitHub
  release source for release discovery.
- Store PNGs in `app-icons/<app-id>-<sha256>.png`, with the full lowercase SHA-256 digest of the
  file bytes. The catalog's `icon_url` must point to the matching raw repository URL and
  `icon_sha256` must contain that digest.
- Developer Build icons follow the same rule in `nightly-icons/`.
- Add attribution and any required licences in `app-icons/`. Leave previously published
  content-addressed icons available for cached catalogs.
- Run `python3 tools/validate_catalog.py` before committing.

The GitHub Actions workflow validates the catalog and, once the signing secret and public key are
configured, copies the publishable files into `published/`, refreshes both signatures, verifies them
against the committed public key, and commits the result. It does not use or contact ArtCraft Services.

## Changing a picture

1. Add or replace JPEGs (1200 × 750 px, 8:5, no metadata, ideally under 150 KB; the launcher
   refuses anything over 2 MB or not a JPEG).
2. Update `ATTRIBUTION.md` in the same change.
3. Tag the result (`v2`, `v3`…) and bump `SCREENSHOTS_REV` in SnipeHub. Older launchers keep
   reading the tag they know, so a published tag must never change.

Every picture's licence is in `ATTRIBUTION.md`: the applications' UI is under each application's
own licence, and the artwork, photos and footage shown are public domain or were made with the
applications themselves.
