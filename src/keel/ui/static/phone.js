"use strict";
// Keel on the phone: at which address it reaches this computer, and which phones may. Also a small QR code maker, so
// the link to add a phone never leaves this computer.

const ON_PHONE = !["127.0.0.1", "localhost"].includes(location.hostname);

if (ON_PHONE) { // only the settings a phone may open
  SECTION_TABS.settings = SECTION_TABS.settings.filter(([page]) => ["phone", "reports"].includes(page));
  document.getElementById("to-settings").setAttribute("href", "#/phone");
}

// a QR code of up to 106 bytes (versions 1 to 5, level L, one block, mask 0) as rows of booleans; null when too long
function qrCode(text) {
  const bytes = [...new TextEncoder().encode(text)];
  const version = [17, 32, 53, 78, 106].findIndex((most) => bytes.length <= most) + 1;
  if (!version) return null;
  const words = [19, 34, 55, 80, 108][version - 1], checks = [7, 10, 15, 20, 26][version - 1], size = 17 + 4 * version;
  let bits = "0100" + bytes.length.toString(2).padStart(8, "0") + bytes.map((b) => b.toString(2).padStart(8, "0")).join("");
  bits += "0".repeat(Math.min(4, words * 8 - bits.length));
  bits += "0".repeat((8 - (bits.length % 8)) % 8);
  const data = bits.match(/.{8}/g).map((b) => parseInt(b, 2));
  for (let pad = 0xec; data.length < words; pad ^= 0xec ^ 0x11) data.push(pad);
  const exp = [], log = [];
  for (let i = 0, x = 1; i < 255; i++) { exp[i] = x; log[x] = i; x = x << 1 ^ (x & 128 ? 0x11d : 0); }
  const times = (a, b) => (a && b ? exp[(log[a] + log[b]) % 255] : 0);
  let maker = [1];
  for (let i = 0; i < checks; i++) maker = [...maker, 0].map((c, k) => c ^ (k ? times(maker[k - 1], exp[i]) : 0));
  const left = [...data, ...Array(checks).fill(0)];
  for (let i = 0; i < words; i++) { const lead = left[i]; maker.forEach((c, k) => (left[i + k] ^= times(c, lead))); }
  const stream = [...data, ...left.slice(words)].map((b) => b.toString(2).padStart(8, "0")).join("");
  const grid = Array.from({ length: size }, () => Array(size).fill(null));
  const square = (row, col, reach, dark) => { for (let r = -reach; r <= reach; r++) for (let c = -reach; c <= reach; c++) if (grid[row + r] && grid[row + r][col + c] !== undefined) grid[row + r][col + c] = dark(Math.max(Math.abs(r), Math.abs(c))); };
  for (const [r, c] of [[3, 3], [3, size - 4], [size - 4, 3]]) square(r, c, 4, (d) => d !== 2 && d !== 4);
  if (version > 1) square(size - 7, size - 7, 2, (d) => d !== 1);
  for (let i = 8; i < size - 8; i++) grid[6][i] = grid[i][6] = i % 2 === 0;
  let rest = 8 << 10; // level L, mask 0
  for (let i = 14; i >= 10; i--) if (rest >> i & 1) rest ^= 0x537 << (i - 10);
  const format = (8 << 10 | rest) ^ 0x5412, bit = (i) => (format >> i & 1) === 1;
  for (let i = 0; i < 15; i++) {
    const at = i < 6 ? i : i < 8 ? i + 1 : size - 15 + i; // down the left finder's side, then the lower one's
    grid[at][8] = bit(i);
    grid[8][i < 8 ? size - 1 - i : i === 8 ? 7 : 14 - i] = bit(i);
  }
  grid[size - 8][8] = true;
  let next = 0;
  for (let right = size - 1, up = true; right > 0; right -= 2, up = !up) {
    if (right === 6) right--;
    for (let i = 0; i < size; i++) for (const col of [right, right - 1]) {
      const row = up ? size - 1 - i : i;
      if (grid[row][col] === null) grid[row][col] = (stream[next++] === "1") !== ((row + col) % 2 === 0);
    }
  }
  return grid;
}

function qrSvg(text) {
  const grid = qrCode(text);
  if (!grid) return "";
  const side = grid.length + 8, path = grid.flatMap((row, r) => row.map((dark, c) => (dark ? `M${c + 4} ${r + 4}h1v1h-1z` : ""))).join("");
  return `<svg class="qr" viewBox="0 0 ${side} ${side}" role="img" aria-label="QR code of the link" shape-rendering="crispEdges"><rect width="${side}" height="${side}" fill="#fff"/><path d="${path}" fill="#000"/></svg>`;
}

// what is on this computer already is ticked; only the next step is open
function phoneWay({ way, port, address }) {
  const order = ["install", "start", "sign-in", "serve", "ready"], at = order.indexOf(way.step);
  const mac = way.system === "mac";
  const install = mac
    ? (way.brew ? UI.code("phone-cmd", "brew install tailscale") : `<p>Get it from <a href="https://tailscale.com/download/mac" target="_blank" rel="noopener">tailscale.com</a>. With <a href="https://brew.sh" target="_blank" rel="noopener">Homebrew</a>, <code>brew install tailscale</code> gives the version that is open source throughout.</p>`)
    : `<p><a href="https://tailscale.com/download/linux" target="_blank" rel="noopener">Install it for your Linux</a>.</p>`;
  const steps = [
    ["Install Tailscale here", `<p>Not on this computer yet. It makes a private network of your own devices.</p>${install}`],
    ["Start it", `<p>It is installed but not running.</p>${mac && way.brew ? UI.code("phone-cmd", "sudo brew services start tailscale") : mac ? "<p>Open the Tailscale app.</p>" : UI.code("phone-cmd", "sudo systemctl enable --now tailscaled")}`],
    ["Sign in, here and on the phone", `<p>Use the same account on both.</p>${UI.code("phone-cmd", mac ? "tailscale up" : "sudo tailscale up")}`],
    ["Give Keel a private address", `<p>Only your own devices can open it.</p>${UI.code("phone-cmd", `tailscale serve --bg ${port}`)}`],
  ];
  const list = UI.steps(steps.map(([title, html], i) => UI.step(i + 1, title, i === at ? `${html}${UI.button("I did it, look again", { id: "phone-again" })}` : "", i < at)));
  const ready = way.step === "ready" && way.address !== address ? `<div class="row"><span>Ready at <code>${esc(way.address)}</code></span><span class="spacer"></span>${UI.button("Use this address", { kind: "primary", id: "phone-use" })}</div>` : "";
  return `${list}${ready}<details class="phone-open"><summary>Is it open source? And a way that is, all of it</summary>
    <p>The program is, and so is Tailscale's app for Android. The service you sign in to, and the windows around the app on Mac and iPhone, are not.</p>
    <p>With a server and a domain name of your own, two open source programs do the same job: OpenSSH brings Keel to the server, and <a href="https://caddyserver.com" target="_blank" rel="noopener">Caddy</a> gives it https. On this computer, left running:</p>
    ${UI.code("phone-ssh", `ssh -N -R 127.0.0.1:${port}:127.0.0.1:${port} you@your-server`)}
    <p>In the server's Caddyfile:</p>${UI.code("phone-caddy", `keel.example.com {\n  reverse_proxy 127.0.0.1:${port}\n}`)}
    <p class="muted">That address is on the public internet. Only a phone you added here gets past its first page.</p></details>`;
}

async function pagePhone() {
  const top = sectionTabs("phone") + UI.header({ title: "Phone", lead: "The same Keel on your phone: see the work, answer and start jobs, chat, add todos." });
  if (ON_PHONE) { main.innerHTML = top + UI.empty("You are on it. Phones are added and removed at the computer."); return; }
  const data = await api("/api/phone");
  const act = (body) => api("/api/phone", body);
  const phone = (d) => `<div class="addon-setting"><div><strong>${esc(d.name)}</strong><span class="muted">Added ${esc(d.added.slice(0, 10))}${d.seen ? `, last here ${esc(d.seen.slice(0, 16).replace("T", " "))}` : ""}</span></div>${UI.button("Remove", { kind: "danger-outline", "data-remove": d.id })}</div>`;
  main.innerHTML = top
    + UI.section("1. A private way to this computer") + UI.card({ html: phoneWay(data) })
    + UI.section("2. Its address") + UI.card({ html: `<div class="row phone-address">${data.address ? `<code>${esc(data.address)}</code>` : '<span class="muted">Not set yet.</span>'}<span class="spacer"></span>${data.address ? UI.button("Check", { id: "phone-check" }) : ""}${UI.button(data.address ? "Change" : "Enter the address", { kind: data.address || data.way.step !== "ready" ? "" : "primary", id: "phone-address" })}</div><p id="phone-said" role="status"></p>` })
    + UI.section("3. Your phones") + UI.card({ html: `${data.devices.map(phone).join("")}<div class="row"><span class="muted">${data.devices.length ? "" : "None yet."}</span><span class="spacer"></span>${UI.button("Add a phone", { kind: data.address ? "primary" : "", id: "phone-add", disabled: !data.address })}</div><div id="phone-invite"></div>` })
    + `<p class="muted">A phone cannot allow commands beyond what a job asks for, change add-ons, secrets or settings, push or merge. Those stay at the computer, which must be on with Keel open.</p>`;
  document.getElementById("phone-address").onclick = guard(async () => {
    const typed = await askText({ title: "The address", label: "It starts with https:// (empty turns the phone off)", value: data.address });
    if (typed === null) return;
    await act({ act: "address", address: typed });
    await pagePhone();
  });
  const look = document.getElementById("phone-again"), use = document.getElementById("phone-use");
  if (look) look.onclick = guard(pagePhone);
  if (use) use.onclick = guard(async () => { await act({ act: "address", address: data.way.address }); await pagePhone(); });
  const check = document.getElementById("phone-check");
  if (check) check.onclick = guard(async () => { const { problem } = await act({ act: "check" }); document.getElementById("phone-said").textContent = problem || "This Keel answers there."; });
  document.getElementById("phone-add").onclick = guard(async () => {
    const { link, seconds } = await act({ act: "invite" });
    document.getElementById("phone-invite").innerHTML = `<div class="phone-invite">${qrSvg(link)}<div><p><strong>Scan it with the phone's camera.</strong> It works once, for ${Math.round(seconds / 60)} minutes.</p>${UI.code("phone-link", link)}<p class="muted">On the phone, choose Add to Home Screen to have it like an app.</p>${UI.button("Done", { id: "phone-done" })}</div></div>`;
    document.getElementById("phone-done").onclick = guard(pagePhone);
  });
  on(main, "[data-remove]", guard(async (b) => { await act({ act: "remove", id: b.dataset.remove }); toast("Removed: it can no longer open Keel"); await pagePhone(); }));
}
