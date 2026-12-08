#!/usr/bin/env node
import { createPublicKey, verify } from "node:crypto";
import { readFileSync } from "node:fs";

const usage = "usage: node tools/verify_catalog_signature.mjs <public-key.pem> <file> [...]";
const [keyPath, ...files] = process.argv.slice(2);
if (!keyPath || files.length === 0) {
  console.error(usage);
  process.exit(2);
}

let key;
try {
  key = createPublicKey(readFileSync(keyPath, "utf8"));
} catch {
  console.error(`could not read a public key from ${keyPath}`);
  process.exit(2);
}
if (key.asymmetricKeyType !== "ed25519") {
  console.error(`${keyPath} is not an Ed25519 public key`);
  process.exit(2);
}

let failed = false;
for (const file of files) {
  try {
    const bytes = readFileSync(file);
    const encoded = readFileSync(`${file}.sig`, "utf8").trim();
    const signature = Buffer.from(encoded, "base64");
    if (signature.length !== 64 || !verify(null, bytes, key, signature)) {
      console.error(`invalid signature for ${file}`);
      failed = true;
    } else {
      console.log(`verified ${file}`);
    }
  } catch (error) {
    console.error(`could not verify ${file}: ${error.message}`);
    failed = true;
  }
}
process.exit(failed ? 1 : 0);
