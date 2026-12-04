# Keel landing page

The public page for [Keel](https://github.com/Eganathan/keel) (`keelhq` on PyPI), meant for `https://keel.eknath.dev`. A small static site on the shared Eknath theme: no framework, no runtime dependencies. Node 20+ builds it; `uv` generates two of its pages from the repository.

| Page | Where it comes from |
|---|---|
| Overview (`index.html`) | written by hand in `src/index.html`: the problem, the harness idea, how it helps you, a day with Keel, what is inside, safety, getting started, upgrades, status, FAQ |
| Guide (`guide.html`) | generated from [`docs/guide.md`](../docs/guide.md), with a contents list |
| Specs (`specs.html`) | generated from `spec/schemas/*.json` and `spec/mcp/*.json`: every schema, and every MCP tool by safety tier, with a filter |

## Develop

```sh
cd site
npm run docs        # regenerate guide.html and specs.html from the repository
npm run build       # copy src/ to dist/ and inject the shared head, header, sub-navigation and footer
npm run serve       # build, then serve dist/ on http://127.0.0.1:4320
npm run check       # syntax checks, shared-theme drift, and generated pages up to date
```

`tests/test_site.py` (part of `uv run pytest`) fails when the generated pages are out of date, when the Specs page does not list every tool, or when the tool count quoted in `src/index.html` or the README is wrong. After changing `docs/guide.md` or anything in `spec/`, run `npm run docs` and commit the result.

## Layout

```
src/index.html          the Overview; <!--@head-->, <!--@header-->, <!--@subnav-->, <!--@footer--> are filled in at build time
src/guide.html          generated (do not edit)
src/specs.html          generated (do not edit)
src/css/site.css        this site's own composition (cards, diagram, timeline, tables, guide and specs)
src/css/ek-*.css        copies of the shared theme (do not edit; see below)
src/js/ek-*.js          copies of the shared theme
src/js/app.js           copy button, tool filter, contents highlighting
src/partials/           head, sub-navigation, and the shared header and footer (header and footer are copies)
src/fonts, src/*.png    shared fonts and icons; favicon.svg is Keel's own
scripts/build.mjs       copies src/ to dist/ and injects the partials (and the footer year)
scripts/sync-theme.mjs  pulls the shared theme in (see below)
scripts/docs.py         generates the Guide and Specs pages
```

## Reusing the shared theme

The palette, type, header, footer, theme toggle and fonts belong to the owner's Command Center (`shared/site-theme`), which every Eknath site consumes. This site keeps committed copies, so it builds on its own, without that checkout:

```sh
npm run sync                 # copy them in from ../../EK-CommandCenter (or --from PATH, or EK_COMMAND_CENTER)
npm run sync:check           # write nothing; exit 1 if a copy has drifted
```

The script renders the header and footer the way Command Center's own sync does for a consumer, with this site's values (title, links to the sibling sites, source link). The footer year stays `{{year}}` in the copy and is filled in at build time. Never edit the copied files here: change them in Command Center, then sync.

## Publishing

`.github/workflows/site.yml` builds `site/` and deploys `site/dist` to GitHub Pages on every push to `main` that touches `site/` (and by hand with "Run workflow"). In the repository settings set **Pages > Source** to "GitHub Actions", and set the custom domain there (`keel.eknath.dev`); the same way the other sites are configured. Nothing in this repository names the domain except the page's canonical links.

After a release, update the "Where it stands" lists in `src/index.html` and run `npm run docs`.
