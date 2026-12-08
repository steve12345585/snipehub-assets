# Catalog signing public key

`launcher-catalog-public.pem` belongs here once the production Ed25519 key pair has been generated.
The public key is not secret and is committed so the signing workflow can verify that the private
key in the `LAUNCHER_CATALOG_SIGNING_KEY` repository secret belongs to the key pinned into SnipeHub.

Generate the pair on a trusted machine, not in CI:

```sh
openssl genpkey -algorithm ED25519 -out launcher-catalog-private.pem
openssl pkey -in launcher-catalog-private.pem -pubout -out launcher-catalog-public.pem
openssl base64 -A -in launcher-catalog-private.pem
```

Put only the final base64 output in the GitHub repository secret named
`LAUNCHER_CATALOG_SIGNING_KEY`. Do not commit or paste the private key. Commit only
`launcher-catalog-public.pem` here and pin the same public key in SnipeHub.
