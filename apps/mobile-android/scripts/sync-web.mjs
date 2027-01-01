import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const srcMobile = path.resolve(root, '..', 'mobile');
const srcSeed = path.resolve(root, '..', 'api', 'app', 'rag', 'data', 'cyber_seed.json');
const destWww = path.resolve(root, 'www');

fs.rmSync(destWww, { recursive: true, force: true });
fs.mkdirSync(destWww, { recursive: true });

for (const name of ['index.html', 'manifest.json', 'sw.js']) {
  const from = path.join(srcMobile, name);
  if (fs.existsSync(from)) {
    fs.copyFileSync(from, path.join(destWww, name));
  }
}

if (fs.existsSync(srcSeed)) {
  fs.copyFileSync(srcSeed, path.join(destWww, 'cyber_seed.json'));
}

console.log('Synced apps/mobile + cyber_seed.json -> apps/mobile-android/www');
