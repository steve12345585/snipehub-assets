#!/usr/bin/env node
import { createPrivateKey, createPublicKey, sign, verify } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";

const usage = "usage: node tools/sign_catalog.mjs <file> [...]";
const files = process.argv.slice(2);
if (files.length === 0) {
  console.error(usage);
  process.exit(2);
}

const encoded = process.env.LAUNCHER_CATALOG_SIGNING_KEY;
if (!encoded) {
  console.error("LAUNCHER_CATALOG_SIGNING_KEY is not set");
  process.exit(2);
}

let privateKey;
try {
  privateKey = createPrivateKey(Buffer.from(encoded, "base64").toString("utf8"));
} catch {
  console.error("LAUNCHER_CATALOG_SIGNING_KEY is not a base64-encoded PKCS#8 PEM private key");
  process.exit(2);
}
if (privateKey.asymmetricKeyType !== "ed25519") {
  console.error("LAUNCHER_CATALOG_SIGNING_KEY is not an Ed25519 key");
  process.exit(2);
}

const signatures = [];
for (const file of files) {
  const bytes = readFileSync(file);
  const signature = sign(null, bytes, privateKey);
  const publicKey = createPublicKey(privateKey);
  if (!verify(null, bytes, publicKey, signature)) {
    console.error(`internal verification failed for ${file}`);
    process.exit(1);
  }
  signatures.push([file, `${signature.toString("base64")}\n`]);
}

for (const [file, signature] of signatures) {
  writeFileSync(`${file}.sig`, signature, "utf8");
  console.log(`signed ${file}`);
}
