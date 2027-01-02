import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const srcMobile = path.resolve(root, '..', 'mobile');
const srcSeed = path.resolve(root, '..', 'api', 'app', 'rag', 'data', 'cyber_seed.json');
const srcPlugins = path.resolve(root, 'native-plugins');
const destWww = path.resolve(root, 'www');
const destJava = path.resolve(root, 'android', 'app', 'src', 'main', 'java', 'org', 'nexusos', 'mobile');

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

let pluginCount = 0;
if (fs.existsSync(path.resolve(root, 'android')) && fs.existsSync(srcPlugins)) {
  fs.mkdirSync(destJava, { recursive: true });
  for (const name of fs.readdirSync(srcPlugins)) {
    if (name.endsWith('.kt')) {
      fs.copyFileSync(path.join(srcPlugins, name), path.join(destJava, name));
      pluginCount += 1;
    }
  }
}

console.log(`Synced apps/mobile + cyber_seed.json -> www (native plugins copied: ${pluginCount})`);
