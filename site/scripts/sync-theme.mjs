// Pulls the shared Eknath site theme into this site, as committed copies, so the site builds on its own.
//
//   node scripts/sync-theme.mjs [--from /path/to/EK-CommandCenter] [--check]
//
// The source is Command Center's shared/site-theme (the owner of the palette, type, header, footer and theme
// toggle). Without --from, the EK_COMMAND_CENTER environment variable is used, then a sibling checkout named
// EK-CommandCenter next to this repository. --check writes nothing and exits non-zero if a copy has drifted.
//
// The header and footer are rendered the way Command Center's own sync renders them for a consumer, with this
// site's values. The footer year is left as {{year}} for scripts/build.mjs to fill in, so a copy never goes stale
// because the calendar moved.
import { copyFile, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const check = args.includes('--check');
const from = args.includes('--from') ? args[args.indexOf('--from') + 1] : null;
const source = path.resolve(from || process.env.EK_COMMAND_CENTER || path.join(root, '../../EK-CommandCenter'), 'shared/site-theme');

// What this site is, and where its sibling sites live (kept in step with Command Center's scripts/sync-site-theme.mjs).
const values = {
  title: 'Keel',
  'main-id': 'main',
  'extra-nav': '',
  year: '{{year}}',
  'feed-url': 'https://md.eknath.dev/index.xml',
  'source-url': 'https://github.com/Eganathan/keel',
  'home-url': 'https://eknath.dev/',
  'blog-url': 'https://md.eknath.dev/',
  'quickref-url': 'https://qref.eknath.dev/',
  'projects-url': 'https://projects.eknath.dev/',
  'home-current': '',
  'blog-current': '',
  'quickref-current': '',
  'projects-current': '',
};
const render = (template) => template.replace(/@@([a-z-]+)@@/g, (_, key) => {
  if (!(key in values)) throw new Error(`Unknown shared shell placeholder: ${key}`);
  return values[key];
});

let stale = false;
async function put(destination, content) {
  const target = path.join(root, 'src', destination);
  let existing = null;
  try { existing = await readFile(target); } catch (error) { if (error.code !== 'ENOENT') throw error; }
  if (existing && Buffer.compare(existing, Buffer.from(content)) === 0) return;
  if (check) { console.error(`Out of date: src/${destination}`); stale = true; return; }
  await mkdir(path.dirname(target), { recursive: true });
  await writeFile(target, content);
  console.log(`Updated src/${destination}`);
}
const read = (name) => readFile(path.join(source, name));

try { await readdir(source); } catch {
  console.error(`The shared theme was not found at ${source}.\nPass --from /path/to/EK-CommandCenter or set EK_COMMAND_CENTER.`);
  process.exit(2);
}

for (const name of ['ek-tokens.css', 'ek-theme.css', 'ek-header.css']) await put(`css/${name}`, await read(name));
for (const name of ['ek-theme.js', 'ek-theme-preference.js']) await put(`js/${name}`, await read(name));
for (const name of (await readdir(path.join(source, 'fonts'))).filter((f) => f.endsWith('.woff2'))) await put(`fonts/${name}`, await read(`fonts/${name}`));
for (const name of ['favicon-16x16.png', 'favicon-32x32.png', 'favicon.ico', 'apple-touch-icon.png']) await put(name, await read(`icons/${name}`));
await put('partials/header.html', render((await read('header.html')).toString('utf8')).trimEnd() + '\n');
await put('partials/footer.html', render((await read('footer.html')).toString('utf8')));

if (stale) process.exit(1);
console.log(check ? 'The shared theme copies are in sync.' : 'The shared theme copies are up to date.');
