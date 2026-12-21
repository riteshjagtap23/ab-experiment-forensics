import { copyFileSync, existsSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const targetDb = resolve(__dirname, '..', '..', 'data', 'processed', 'forensics.duckdb');
const sampleDb = resolve(__dirname, '..', '..', 'data', 'sample_forensics.duckdb');

if (existsSync(targetDb)) {
  console.log(`[ensure-db] Using existing ${targetDb}`);
} else if (existsSync(sampleDb)) {
  mkdirSync(dirname(targetDb), { recursive: true });
  copyFileSync(sampleDb, targetDb);
  console.log(`[ensure-db] Copied fallback sample DB to ${targetDb}`);
} else {
  throw new Error(`Missing DuckDB source: neither ${targetDb} nor ${sampleDb} exists.`);
}
