// Builds the static site: copies src/ to dist/ and injects the shared header and footer into every page.
// Zero dependencies. The partials are generated from Command Center shared/site-theme (see README.md).
import { cp, mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const src = path.join(root, 'src');
const dist = path.join(root, 'dist');
const year = String(new Date().getFullYear());
const header = await readFile(path.join(src, 'partials/header.html'), 'utf8');
const head = await readFile(path.join(src, 'partials/head.html'), 'utf8');
const subnav = await readFile(path.join(src, 'partials/subnav.html'), 'utf8');
const footer = (await readFile(path.join(src, 'partials/footer.html'), 'utf8')).replaceAll('{{year}}', year);

await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
for (const entry of await readdir(src, { withFileTypes: true })) {
  if (entry.name === 'partials') continue;
  const from = path.join(src, entry.name);
  const to = path.join(dist, entry.name);
  if (entry.isFile() && entry.name.endsWith('.html')) {
    const name = path.basename(entry.name, '.html');
    const here = subnav.replace(new RegExp(`(<a href="[^"]*" data-page="${name}")`), '$1 aria-current="page"');
    const page = (await readFile(from, 'utf8'))
      .replace('<!--@head-->', head.trimEnd())
      .replace('<!--@header-->', header.trimEnd())
      .replace('<!--@subnav-->', here.trimEnd())
      .replace('<!--@footer-->', footer.trimEnd());
    await writeFile(to, page);
  } else {
    await cp(from, to, { recursive: true });
  }
}
console.log('Built dist/');
