// Keel landing page: the install command's copy button. Code blocks get theirs from the shared ek-theme.js.
document.querySelectorAll('[data-copy-source]').forEach((box) => {
  const button = box.querySelector('[data-copy]');
  const code = box.querySelector('code');
  if (!button || !code) return;
  button.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(code.textContent); button.textContent = 'Copied!'; }
    catch { button.textContent = 'Select to copy'; }
    setTimeout(() => { button.textContent = 'Copy'; }, 2000);
  });
});

// Specs page: filter the tool catalogue as you type.
const filter = document.getElementById('tool-filter');
if (filter) {
  const tools = [...document.querySelectorAll('.tool')];
  const status = document.getElementById('tool-count');
  filter.addEventListener('input', () => {
    const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const tool of tools) {
      const match = words.every((w) => tool.dataset.text.includes(w));
      tool.hidden = !match;
      if (match) shown += 1;
    }
    document.querySelectorAll('.tier-group').forEach((g) => { g.hidden = ![...g.querySelectorAll('.tool')].some((t) => !t.hidden); });
    if (status) status.textContent = `${shown} of ${tools.length} tools`;
  });
}

// Guide page: highlight the section being read in the contents list.
const toc = document.querySelectorAll('.toc-side a');
if (toc.length && 'IntersectionObserver' in window) {
  const byId = new Map([...toc].map((a) => [a.getAttribute('href').slice(1), a]));
  const seen = new Set();
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) entry.isIntersecting ? seen.add(entry.target.id) : seen.delete(entry.target.id);
    const first = [...byId.keys()].find((id) => seen.has(id));
    if (first) toc.forEach((a) => a.classList.toggle('on', a === byId.get(first)));
  }, { rootMargin: '-80px 0px -65% 0px' });
  byId.forEach((_, id) => { const el = document.getElementById(id); if (el) observer.observe(el); });
}
