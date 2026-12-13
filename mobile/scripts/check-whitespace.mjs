import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ignored = new Set(['node_modules', '.expo', '.npm-cache-phase12', '.npm-cache', '.tmp-phase12', '.build-android-check', 'android', 'ios', 'coverage']);
const textExtensions = new Set(['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.json', '.md', '.yml', '.yaml', '.xml', '.plist', '.properties', '.gradle', '.txt']);
const files = [];
function walk(directory) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    if (entry.isDirectory() && ignored.has(entry.name)) continue;
    const absolute = path.join(directory, entry.name);
    if (entry.isDirectory()) walk(absolute);
    else if (textExtensions.has(path.extname(entry.name)) || entry.name === '.env.example') files.push(absolute);
  }
}
walk(root);
const errors = [];
for (const file of files) {
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  lines.forEach((line, index) => { if (/[\t ]+$/.test(line)) errors.push(`${path.relative(root, file)}:${index + 1}`); });
}
if (errors.length) {
  errors.forEach(line => process.stderr.write(`trailing whitespace: ${line}\n`));
  process.exitCode = 1;
} else {
  process.stdout.write(`PASS trailing-whitespace scan: ${files.length} source, config, and documentation files.\n`);
}
