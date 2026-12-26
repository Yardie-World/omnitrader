// Copies the standalone "Autonomous Desk 3D" reel (repo: creative/autonomous-desk-3d)
// into public/desk3d so the app serves it at /desk3d/index.html and the /desk
// page can embed it. Vite copies public/ verbatim into dist/.
//
// The creative folder stays the single source of truth; rebuild its bundle.js
// with esbuild first, then run `npm run build` (which calls this script).
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = path.resolve(here, '..');
const repoDir = path.resolve(frontendDir, '..');
const src = path.join(repoDir, 'creative', 'autonomous-desk-3d');
const dest = path.join(frontendDir, 'public', 'desk3d');

const files = [
  'index.html',
  'styles.css',
  'bundle.js',
  'assets/fonts.css',
  'assets/fonts/SpaceGrotesk.woff2',
  'assets/fonts/JetBrainsMono.woff2',
];

if (!fs.existsSync(path.join(src, 'bundle.js'))) {
  // Standalone source not present (e.g. building from a trimmed checkout):
  // keep whatever is already in public/desk3d and let the build continue.
  console.warn('[sync-desk3d] creative/autonomous-desk-3d/bundle.js not found — keeping existing public/desk3d');
  process.exit(0);
}

let copied = 0;
for (const rel of files) {
  const from = path.join(src, rel);
  const to = path.join(dest, rel);
  if (!fs.existsSync(from)) {
    console.warn('[sync-desk3d] missing source file, skipped:', rel);
    continue;
  }
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.copyFileSync(from, to);
  copied += 1;
}
console.log(`[sync-desk3d] copied ${copied}/${files.length} files -> ${path.relative(repoDir, dest)}`);
