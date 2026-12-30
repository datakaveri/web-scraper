const $ = s => document.querySelector(s);
const api = (path, opts) => fetch(path, opts).then(r => r.json());
const $$ = s => [...document.querySelectorAll(s)];
let mode = "topic", current = null, timer = null, lastCards = "";
const openCards = new Set(), detailCache = {}, detailTab = {};
const resetCards = () => { openCards.clear(); lastCards = ""; for (const k in detailCache) delete detailCache[k]; };
const esc = s => (s ?? "").toString().replace(/[&<>]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;"}[c]));
const kb = n => n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(0) + " KB" : (n / 1048576).toFixed(1) + " MB";

$$("#modeTabs button").forEach(b => b.onclick = () => {
  mode = b.dataset.mode;
  $$("#modeTabs button").forEach(x => x.classList.toggle("on", x === b));
  $$(".pane").forEach(p => p.classList.toggle("hidden", p.dataset.pane !== mode));
});
function setMode(m) { $$("#modeTabs button").find(b => b.dataset.mode === m)?.click(); }
// top tabs: New run / Live run / History
function view(v) {
  if (v === "history") loadHistory();
  $$(".view").forEach(s => s.classList.toggle("hidden", s.id !== "view-" + v));
  $$("#nav button").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  scrollTo(0, 0);
}
$$("#nav button").forEach(b => b.onclick = () => view(b.dataset.view));
$$("[data-go]").forEach(a => a.onclick = e => { e.preventDefault(); view(a.dataset.go); });
$("#home").onclick = e => { e.preventDefault(); view("new"); };
function showRun(on) { $("#liveEmpty").classList.toggle("hidden", on); $("#live").classList.toggle("hidden", !on); if (!on) $("#results").classList.add("hidden"); }

function sites() {
  const picked = $$("#sitesBox input[type=checkbox]:checked").map(c => c.value);
  const other = $("#sitesOther").value.split(",").map(x => x.trim()).filter(Boolean);
  return [...picked, ...other].join(",");
}
function body() {
  const b = {mode, page_engine: $("#page_engine").value, depth: $("#depth").value, want: $("#want").value,
    engine_gemini: $("#engine_gemini").checked, robots: $("#robots").value,
    max_pages: $("#max_pages").value, max_minutes: $("#max_minutes").value, scroll: $("#scroll").value, cookies: $("#cookies").value, explorer: $("#explorer").value, priority_on: $("#priority_on").checked, captcha_on: $("#captcha_on").checked, skip_on: $("#skip_on").checked, skip: $("#skip").value.trim(), proxy: $("#proxy").value.trim(), model: $("#model").value,
    stealth: $("#stealth").checked, ua: $("#ua").value, browser_first: $("#browser_first").checked,
    show: [["c4a_headless", "crawl4ai"], ["pw_headless", "playwright"], ["sc_headless", "scrapling"]].filter(([i]) => !$("#" + i).checked).map(([, e]) => e).join(","),
    pw_search: $("#pw_search_on").checked ? $("#pw_search").value.trim() : "", pw_wait: $("#pw_wait").value, pw_actions: $("#pw_actions").checked, ask: $("#ask").checked,
    sc_cloudflare: $("#sc_cloudflare").checked, sc_idle: $("#sc_idle").checked,
    types: $("#types").value, max_file_mb: $("#max_file_mb").value, parallel: parN};
  if (mode === "topic") Object.assign(b, {topic: $("#topic").value.trim(), sites: sites(), since: $("#since").value, search_engine: $("#search_engine").value, count: $("#count").value});
  if (b.robots === "pick") b.robots_skip = $$("#rulesBox input:not(:checked)").map(c => c.value);
  if (mode === "urls") b.urls = $("#urls").value.split("\n");
  if (mode === "pdf") b.pdf = pdfPath;
  return b;
}

// ---- input helpers: topic chips, domain multi-select, PDF upload, depth hint, Gemini models
let pdfPath = "";
$$("#topicChips button").forEach(c => c.onclick = () => { $("#topic").value = c.textContent; $$("#topicChips button").forEach(x => x.classList.toggle("on", x === c)); });
function sitesLabel() { const v = sites(); $("#sitesSum").textContent = v ? v.split(",").join(", ") : "Any domain"; }
$$("#sitesBox input").forEach(i => i.addEventListener("input", sitesLabel));
document.addEventListener("click", e => { if (!$("#sitesBox").contains(e.target)) $("#sitesBox").open = false; });
async function upload(f) {
  if (!f) return;
  $("#dropText").textContent = "uploading " + f.name + "…";
  const r = await fetch("/api/upload?filename=" + encodeURIComponent(f.name), {method: "POST", body: f}).then(x => x.json());
  if (r.error) { pdfPath = ""; $("#dropText").innerHTML = `<b class="err">${esc(r.error)}</b> · choose another`; return; }
  pdfPath = r.path; $("#drop").classList.add("got");
  $("#dropText").innerHTML = `<b>${esc(f.name)}</b> · ${kb(f.size)} · <u>change</u>`;
}
$("#pdffile").onchange = e => upload(e.target.files[0]);
["dragover", "dragenter"].forEach(ev => $("#drop").addEventListener(ev, e => { e.preventDefault(); $("#drop").classList.add("over"); }));
["dragleave", "drop"].forEach(ev => $("#drop").addEventListener(ev, e => { e.preventDefault(); $("#drop").classList.remove("over"); }));
$("#drop").addEventListener("drop", e => upload(e.dataTransfer.files[0]));
function depthHint() {
  const d = $("#depth").value, w = +$("#want").value || 0;
  $("#depthHint").textContent =
    d === "" && !w ? "A site's home page: 2 levels of its pages. Any other address: only that page (depth 0)." :
    d === "" && w ? `Goes deeper on the same site until ${w} files are found (or Max pages is reached).` :
    !w ? `Depth ${d}: the page${+d ? ` + ${d} level${+d > 1 ? "s" : ""} of linked pages on the same site` : " only"}, up to Max pages.` :
    `Depth ${d}, stops early once ${w} files are found.`;
}
["#depth", "#want"].forEach(id => $(id).addEventListener("input", depthHint)); depthHint();
api("/api/models").then(r => {
  const ms = r.models || [], def = ms.includes("gemini-3.5-flash") ? "gemini-3.5-flash" : ms[0];
  $("#model").innerHTML = ms.map(m => `<option ${m === def ? "selected" : ""}>${esc(m)}</option>`).join("");
});
$("#engine_gemini").addEventListener("change", e => $("#model").disabled = !e.target.checked);
// robots.txt: say what the choice means
const ROBOTS = {
  ignore_disallow: "Reads robots.txt and still slows down when the site asks (Crawl-delay, 429), but visits pages robots.txt says to skip.",
  respect: "Reads robots.txt and skips every page it says to skip. Most polite; some sites then give nothing.",
  off: "Does not read robots.txt at all: no Disallow, no Crawl-delay. The pipeline's own 1-second delay and 429 back-off still apply."};
const robotsHint = () => $("#robotsHint").textContent = ROBOTS[$("#robots").value];
ROBOTS.pick = "Reads each site's robots.txt and lists its Disallow rules. Untick a rule to visit those pages anyway; ticked rules are followed.";
$("#robots").addEventListener("change", () => { robotsHint(); loadRules(); }); robotsHint();
// "Let me pick the rules": read each site's robots.txt and show its Disallow rules as checkboxes
let rulesFor = "";
async function loadRules() {
  const box = $("#rulesBox"), on = $("#robots").value === "pick";
  box.classList.toggle("hidden", !on); if (!on) return;
  if (mode !== "urls") { rulesFor = ""; box.innerHTML = '<div class="faint">Rules can be picked for Web addresses. For a topic or PDF the sites are not known yet, so every rule is followed.</div>'; return; }
  const urls = $("#urls").value.split("\n").map(u => u.trim()).filter(Boolean), key = urls.join(" ");
  if (key === rulesFor) return; rulesFor = key;
  if (!urls.length) { box.innerHTML = '<div class="faint">Add web addresses first.</div>'; return; }
  box.innerHTML = '<div class="faint">reading robots.txt…</div>';
  const r = await api("/api/robots", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({urls})});
  box.innerHTML = (r.sites || []).map(h => `<div class="rhost"><b>${esc(h.host)}</b> <span class="faint">${esc(h.status || "")}</span></div>` +
    (h.rules.length ? h.rules.map(x => `<label class="chk"><input type="checkbox" checked value="${esc(h.host + x)}"> <code>Disallow: ${esc(x)}</code></label>`).join("")
                    : '<div class="faint">no Disallow rules</div>')).join("");
}
$("#urls").addEventListener("change", loadRules);
// web address presets: each chip adds or removes its lines
const urlLines = () => $("#urls").value.split("\n").map(u => u.trim()).filter(Boolean);
// Real sites, one per kind of blocker (checked with the Blocker test); only Cloudflare uses a test page
const BLOCKER_SITES = [  // checked from India on 3 Nov 2026
  ["https://www.google.com/search?q=gdp+india", "robots.txt + CAPTCHA"],
  ["https://www.google.com/recaptcha/api2/demo", "CAPTCHA"],
  ["https://github.com/settings/profile", "login wall"],
  ["https://www.data.gov.in/", "access denied, browser refused"],
  ["https://www.nseindia.com/", "blocks everything (Akamai)"],
  ["https://www.hulu.com/welcome", "bot protection (Akamai), needs JavaScript"],
  ["https://www.reddit.com/r/india/", "robots.txt, CAPTCHA, JavaScript"],
  ["https://www.youtube.com/", "content in iframes"],
  ["https://stackoverflow.com/questions", "Cloudflare, scroll loading, download button"]];
$("#blkSites").dataset.urls = BLOCKER_SITES.map(x => x[0]).join(" ");
// Sign-in check: our own test pages (testsite.py) on this server: 2 logins, 2 CAPTCHAs, a cookie wall
$("#signCheck").dataset.urls = ["/test/login?n=1", "/test/login?n=2", "/test/captcha?n=1", "/test/captcha?n=2", "/test/cookies"]
  .map(p => location.origin + p).join(" ");
$("#blkSites").title = "Real sites, one per kind of blocker:\n" + BLOCKER_SITES.map(x => x[1] + ": " + new URL(x[0]).host).join("\n");
$$("#urlChips button[data-urls]").forEach(c => c.onclick = () => {
  const mine = c.dataset.urls.split(" "), cur = urlLines(), on = !c.classList.contains("on");
  $("#urls").value = (on ? [...cur, ...mine.filter(u => !cur.includes(u))] : cur.filter(u => !mine.includes(u))).join("\n");
  if (c.id === "signCheck") {                                     // you solve them yourself, from zero each time
    $("#ask").checked = on;
    if (on) fetch("/test/reset").then(r => r.ok).catch(() => false).then(ok => { if (ok) return;
      $("#blkMsg").hidden = false; $("#blkMsg").className = "note err";
      $("#blkMsg").textContent = "The test pages are not running in this server yet: close the server window and start it again, then press Ctrl+F5."; });
  }
  if (c.dataset.search) { $("#pw_search").value = on ? c.dataset.search : ""; $("#pw_search_on").checked = on; searchOn(); }  // search check
  if (c.dataset.types) { $("#types").value = on ? c.dataset.types.split(" ").join(", ") : TYPES_DEFAULT; syncTypeChips(); }
  syncUrlChips(); loadRules();
});
function syncUrlChips() { const cur = urlLines(); $$("#urlChips button[data-urls]").forEach(c => c.classList.toggle("on", c.dataset.urls.split(" ").every(u => cur.includes(u)))); }
$("#urls").addEventListener("input", syncUrlChips);
$$("#modeTabs button").forEach(b => b.addEventListener("click", loadRules));
// engine settings popup: the gear opens it, one tab per engine (the chosen page engine's tab first)
const engTab = e => { $$("#engTabs button").forEach(b => b.classList.toggle("on", b.dataset.eng === e)); $$("#engdlg .eng-set").forEach(s => s.classList.toggle("hidden", s.dataset.set !== e)); };
$$("#engTabs button").forEach(b => b.onclick = () => engTab(b.dataset.eng));
$("#gear").onclick = () => { const pe = $("#page_engine").value; engTab(pe === "auto" ? "general" : pe); $("#engdlg").showModal(); };
$("#gearGeneral").onclick = () => { engTab("general"); $("#engdlg").showModal(); };
$("#engdone").onclick = $("#engclose").onclick = () => $("#engdlg").close();
$("#engdlg").addEventListener("click", e => { if (e.target === $("#engdlg")) $("#engdlg").close(); });   // click outside closes
const ENG_DEFAULTS = {};
$$("#engdlg input[type=checkbox], #engdlg select").forEach(i => ENG_DEFAULTS[i.id] = i.type === "checkbox" ? i.checked : i.value);
$("#engreset").onclick = () => { for (const id in ENG_DEFAULTS) { const i = $("#" + id); if (i.type === "checkbox") i.checked = ENG_DEFAULTS[id]; else if (id !== "model") i.value = ENG_DEFAULTS[id]; }
  $("#proxy").value = ""; $("#model").disabled = !$("#engine_gemini").checked; searchOn(); cookieHint(); };
const COOKIE = {necessary: "Clicks 'Necessary only' (or Reject); only when the banner has neither, 'Accept all'.",
  reject: "Clicks 'Necessary only' or 'Reject'; never accepts. A banner with only 'Accept' stays.",
  accept: "Clicks 'Accept all'.", off: "Leaves banners alone; a cookie wall may then hide the page."};
const cookieHint = () => $("#cookieHint").textContent = COOKIE[$("#cookies").value];
$("#cookies").addEventListener("change", cookieHint); cookieHint();
const searchOn = () => { $("#pw_search").disabled = !$("#pw_search_on").checked; if (!$("#pw_search_on").checked) $("#pw_search").blur(); };
$("#pw_search_on").addEventListener("change", () => { searchOn(); if ($("#pw_search_on").checked) $("#pw_search").focus(); }); searchOn();
// file types: a drop-down like "Only these domains" — each group with its endings, and Others (comma separated)
const TYPES_DEFAULT = ".pdf, .csv, .xlsx, .xls, .doc, .docx";
const TGROUPS = [["Documents", ".pdf .doc .docx .ppt .pptx .odt .rtf .txt"], ["Data", ".csv .xls .xlsx .ods .json .xml"],
  ["Archives", ".zip .7z .rar .gz .tar"], ["Images", ".png .jpg .jpeg .gif .webp .svg"], ["Video", ".mp4 .mov .webm .mkv"], ["Audio", ".mp3 .wav .m4a"]]
  .map(([n, t]) => [n, t.split(" ")]);
const ALLT = TGROUPS.flatMap(g => g[1]);
$("#typesList").innerHTML = TGROUPS.map(([n, ts]) => `<div class="tgrp"><label class="chk ghead"><input type="checkbox" data-g="${n}"> <b>${n}</b></label>` +
  `<div class="texts">${ts.map(t => `<label class="chk"><input type="checkbox" value="${t}"> ${t}</label>`).join("")}</div></div>`).join("") +
  `<input id="typesOther" placeholder="others, comma separated: .epub, .kml">`;
const typeList = () => $("#types").value.split(/[\s,]+/).map(t => t.trim().toLowerCase()).filter(Boolean).map(t => t.startsWith(".") ? t : "." + t);
function typesLabel() {
  const cur = typeList(), parts = [];                            // group names, not every ending: "Documents (3), Data, .epub"
  for (const [n, ts] of TGROUPS) { const k = ts.filter(t => cur.includes(t)).length; if (k) parts.push(k === ts.length ? n : `${n} (${k})`); }
  parts.push(...cur.filter(t => !ALLT.includes(t)));
  $("#typesSum").textContent = parts.length ? parts.join(", ") : "None: pages only";
  $("#typesSum").title = cur.join(" ");
}
function syncTypeChips() {                                     // from the hidden value into the boxes
  const cur = typeList();
  $$("#typesList .texts input").forEach(c => c.checked = cur.includes(c.value));
  $$("#typesList .ghead input").forEach(g => { const ts = TGROUPS.find(x => x[0] === g.dataset.g)[1], n = ts.filter(t => cur.includes(t)).length;
    g.checked = n === ts.length; g.indeterminate = n > 0 && n < ts.length; });
  $("#typesOther").value = cur.filter(t => !ALLT.includes(t)).join(", ");
  typesLabel();
}
function typesFromBoxes() {                                    // from the boxes into the hidden value
  const picked = $$("#typesList .texts input:checked").map(c => c.value);
  const other = $("#typesOther").value.split(",").map(t => t.trim().toLowerCase()).filter(Boolean).map(t => t.startsWith(".") ? t : "." + t);
  $("#types").value = [...picked, ...other.filter(t => !picked.includes(t))].join(", ");
  syncTypeChips();
}
$$("#typesList .ghead input").forEach(g => g.addEventListener("change", () => {
  const ts = TGROUPS.find(x => x[0] === g.dataset.g)[1];
  $$("#typesList .texts input").forEach(c => { if (ts.includes(c.value)) c.checked = g.checked; });
  typesFromBoxes();
}));
$$("#typesList .texts input").forEach(c => c.addEventListener("change", typesFromBoxes));
$("#typesOther").addEventListener("change", typesFromBoxes);
document.addEventListener("click", e => { if (!$("#typesBox").contains(e.target)) $("#typesBox").open = false; });
syncTypeChips();
document.querySelectorAll(".info").forEach(b => b.onclick = () => b.classList.toggle("open"));   // click also shows the text
// Sign in now: enter an address, a window opens there, you sign in, the login is kept for that site
$("#signin").onclick = () => { $("#sgUrl").value = mode === "urls" ? (urlLines()[0] || "") : ""; $("#sgMsg").textContent = ""; $("#sgdlg").showModal(); $("#sgUrl").focus(); };
$("#sgClose").onclick = () => $("#sgdlg").close();
$("#sgForm").onsubmit = async e => {
  e.preventDefault();
  let url = $("#sgUrl").value.trim();
  if (url && !/^https?:\/\//i.test(url)) url = "https://" + url;
  try { new URL(url); } catch (_) { $("#sgMsg").className = "note err"; $("#sgMsg").textContent = "Enter a web address, e.g. https://portal.example.gov.in/login"; return; }
  const r = await api("/api/signin", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({url})}).catch(() => ({error: "server not reachable"}));
  $("#sgMsg").className = "note" + (r.error ? " err" : "");
  $("#sgMsg").textContent = r.error || `A window opened on ${new URL(url).host}. Sign in there, then close it: the login is kept for this site.`;
  if (!r.error) $("#signMsg").textContent = "last: " + new URL(url).host;
};
// put a run's settings back into the New run form
function fillForm(b) {
  if (!b) return;
  setMode(b.mode || "topic");
  const set = (id, v) => { const i = $("#" + id); if (!i || v === undefined || v === null) return; if (i.type === "checkbox") i.checked = !!v; else i.value = v; };
  ["topic", "since", "search_engine", "page_engine", "depth", "want", "robots", "max_pages", "max_minutes", "scroll", "cookies", "explorer", "priority_on", "captcha_on", "skip_on", "skip", "proxy", "ua", "pw_wait", "pw_search", "count", "ask", "types", "max_file_mb",
   "engine_gemini", "stealth", "browser_first", "pw_actions", "sc_cloudflare", "sc_idle"].forEach(k => set(k, b[k]));
  if (b.cookies === undefined) set("cookies", "necessary");
  set("pw_search_on", !!(b.pw_search || "").trim()); searchOn(); cookieHint();
  if (b.model) { if (![...$("#model").options].some(o => o.value === b.model)) $("#model").add(new Option(b.model)); $("#model").value = b.model; }
  const shown = (b.show || "").split(",");
  set("c4a_headless", !shown.includes("crawl4ai")); set("pw_headless", !shown.includes("playwright")); set("sc_headless", !shown.includes("scrapling"));
  if (b.urls) $("#urls").value = b.urls.filter(u => u.trim()).join("\n");
  const ss = (b.sites || "").split(",").filter(Boolean), boxes = $$("#sitesBox input[type=checkbox]");
  boxes.forEach(c => c.checked = ss.includes(c.value));
  $("#sitesOther").value = ss.filter(s => !boxes.some(c => c.value === s)).join(", ");
  sitesLabel(); syncTypeChips();
  if (b.pdf) { pdfPath = b.pdf; $("#drop").classList.add("got"); $("#dropText").innerHTML = `<b>${esc(b.pdf.split(/[\\/]/).pop())}</b> · from History · <u>change</u>`; }
  depthHint(); robotsHint(); syncUrlChips(); rulesFor = ""; loadRules();
}

$("#run").onclick = async () => {
  $("#msg").textContent = ""; $("#msg").className = "msg";
  const r = await api("/api/run", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body())});
  if (r.error) { $("#msg").textContent = r.error; $("#msg").className = "msg err"; return; }
  current = r.name; resetCards();
  $("#run").disabled = true; $("#stop").classList.remove("hidden"); $("#livedot").classList.remove("hidden");
  showRun(true); $("#results").classList.add("hidden");
  $("#linkcards").innerHTML = '<div class="faint">starting…</div>';
  view("live");
  poll(); timer = setInterval(poll, 1200);
  loadHistory();
};
$("#stop").onclick = () => current && ($("#stop").classList.add("hidden"), $("#elapsed").textContent += " · stopping…", poll && setTimeout(poll, 800), true) && api("/api/stop", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: current})});
$("#openfolder").onclick = () => current && api("/api/open?name=" + encodeURIComponent(current));

// ---- links at the same time: top-right setting with a memory check
let parN = 1;
try { parN = +localStorage.getItem("parallel") || 1; } catch (e) {}
$("#parVal").textContent = parN;
const PER_LINK = [300, 500];                                         // MB per link working at once (its browser)
const PAR_MAX = 16;
let mem = null;
async function parShow(n) {
  n = Math.max(1, Math.min(PAR_MAX, n));
  parN = n; $("#parVal").textContent = n; $("#parNum").textContent = n;
  try { localStorage.setItem("parallel", n); } catch (e) {}
  const m = mem || (mem = await api("/api/memory").catch(() => null));
  if (!m || !m.total_mb) { mem = null; $("#parMsg").textContent = "Could not read the memory (restart app.py)."; return; }
  const gb = x => (x / 1024).toFixed(1) + " GB", pct = x => Math.max(0, Math.min(100, x / m.total_mb * 100));
  const used = m.total_mb - m.available_mb, lo = (n - 1) * PER_LINK[0], hi = (n - 1) * PER_LINK[1], left = m.available_mb - hi;
  $("#memTop").innerHTML = `<b>${gb(used)}</b> of ${gb(m.total_mb)} used`;
  $("#memUsed").style.width = pct(used) + "%";
  $("#memNeed").style.left = pct(used) + "%";
  $("#memNeed").style.width = Math.min(100 - pct(used), pct(hi)) + "%";
  $("#memUsedT").textContent = gb(used);
  $("#memNeedT").textContent = n === 1 ? "none" : `~${gb(lo)}–${gb(hi)}`;
  $("#memFreeT").textContent = left > 0 ? `~${gb(left)}` : "nothing";
  const bad = left < 1024, tight = left < 2048;
  $("#memNeed").className = "memneed" + (bad ? " bad" : tight ? " tight" : "");
  $("#parMsg").className = "pmsg" + (bad ? " bad" : tight ? " tight" : " ok");
  $("#parMsg").textContent = n === 1 ? "One at a time: safest, no extra memory." :
    bad ? `Too many: would leave ${left > 0 ? "under 1 GB" : "no memory"} free. Browsers may crash.` :
    tight ? `Tight: about ${gb(left)} left. Close heavy programs first.` :
    `Fine: about ${gb(left)} stays free.`;
}
$("#parBtn").onclick = () => { mem = null; $("#pardlg").showModal(); parShow(parN); };
$("#parNum").addEventListener("wheel", e => { e.preventDefault(); parShow(parN + (e.deltaY > 0 ? 1 : -1)); }, {passive: false});
$("#parNum").onkeydown = e => { const d = {ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1}[e.key]; if (d) { e.preventDefault(); parShow(parN + d); } };
$("#parMinus").onclick = () => parShow(parN - 1);
$("#parPlus").onclick = () => parShow(parN + 1);
$("#parClose").onclick = $("#parDone").onclick = () => $("#pardlg").close();
// which step a timestamped log line starts (it lasts until the next timestamped line); "" = not timed
function stageOf(line, cur) {
  if (/^L\d{3} /.test(line)) return "Quick look";
  if (/classifier: playwright/.test(line)) return "Opening page (Playwright)";
  if (/classifier:/.test(line)) return "";
  if (/login form|sign in to .* in the window|signs in/.test(line)) return "Login";
  if (/Playwright: search/.test(line)) return "Search";
  if (/Crawl4AI engine/.test(line)) return "Page scraping (Crawl4AI)";
  if (/Scrapling engine/.test(line)) return "Cloudflare pass + scraping (Scrapling)";
  if (/Markdown by Crawl4AI/.test(line)) return "Markdown";
  if (/^\s*file\s+\S/.test(line)) return "Saving files";
  return "";
}
// turn the run log into one card per link, with engine + live counts
function parseLog(log) {
  const links = []; let cur = null;
  for (const raw of (log || "").split("\n")) {
    let line = raw.replace(/^\[\d\d:\d\d:\d\d\]\s?/, "");
    let m;
    if ((m = line.match(/^(L\d{3}): (.*)/))) {                          // links at the same time: the line says its link
      const owner = links.find(x => x.id === m[1]);
      if (owner) { cur = owner; line = "  " + m[2]; }
    }
    const t = raw.match(/^\[(\d\d):(\d\d):(\d\d)\]/), ts = t ? +t[1] * 3600 + +t[2] * 60 + +t[3] : null;
    if (ts !== null && cur && cur.stage !== undefined) {               // a timestamped line ends the step before it
      const d = (ts - cur.stageAt + 86400) % 86400;
      if (cur.stage) cur.times[cur.stage] = (cur.times[cur.stage] || 0) + d;
      cur.stage = undefined;
    }
    if ((m = line.match(/^(L\d{3}) (https?:\/\/\S+)/))) { cur = {id: m[1], url: m[2], engine: "", files: 0, pages: 0, running: true, note: "", chain: [], hops: [], times: {}}; links.push(cur); }
    if (!cur) continue;
    if (ts !== null) { cur.stage = stageOf(line, cur); cur.stageAt = ts; }
    if (/^L\d{3} https?:/.test(line)) continue;
    if ((m = line.match(/classifier: (crawl4ai|playwright|scrapling) because (.*)/))) { cur.why = m[2]; cur.engine = {crawl4ai: "Crawl4AI", playwright: "Playwright", scrapling: "Scrapling"}[m[1]]; continue; }
    if (/classifier: Crawl4AI got no page/.test(line)) { cur.why = `tried Crawl4AI first (${cur.why}), Crawl4AI got no page, so Scrapling retried`; cur.engine = "Scrapling"; cur.retried = true; continue; }
    const step = /Scrapling engine/.test(line) ? "Scrapling" : /Crawl4AI engine/.test(line) ? "Crawl4AI" :
      /Playwright: search|login form: Playwright|sign in to .* in the window/.test(line) ? "Playwright" : "";
    if (step && cur.chain[cur.chain.length - 1] !== step) cur.chain.push(step);
    if ((m = line.match(/hand-off: (.*)/))) cur.hops.push(m[1].replace(/->/g, "→"));
    if (cur.chain.length) cur.engine = cur.chain.join(" → ");
    if ((m = line.match(/(\d+) pages, \d+ file links/))) cur.pages = +m[1];
    if (/^\s*file\s+\S/.test(line)) cur.files++;
  }
  return links;
}
// topic search: relevance score (Jina Reranker, AI; Tavily its own) and source check (rules on the address)
const TRUST = {official: "Official", academic: "Academic", known: "Known org", news: "News", reference: "Reference", unknown: "Unknown source", forum: "Forum / blog"};
function srcHTML(x) {
  // both relevance scores of a search result, each from its own engine; a missing one says why
  const lvl = v => v >= 0.7 ? "high" : v >= 0.4 ? "mid" : "low";
  const fb = x.found_by ? Object.entries(x.found_by).map(([e, p]) => `${{langsearch: "LangSearch", tavily: "Tavily", jina: "Jina"}[e] || "Metasearch"} #${p}`).join(", ") : `#${x.search_rank}`;
  const ls = x.score == null
    ? `<span class="rel na" title="No Jina score: ${esc(x.score_why || (x.rerank && x.rerank.why) || "reranker not used")}">Jina –</span>`
    : `<span class="rel ${lvl(x.score)}" title="Jina Reranker: ${x.score.toFixed(2)} of 1 for this title + snippet against the topic. Found by: ${esc(fb)}">Jina ${x.score.toFixed(2)}</span>`;
  const tv = x.engine_score == null
    ? (x.engine_score_why && x.engine_score_why !== "Tavily was not used" ? `<span class="rel na" title="${esc(x.engine_score_why)}">Tavily –</span>` : "")
    : `<span class="rel ${lvl(x.engine_score)}" title="Tavily's own relevance score: ${x.engine_score.toFixed(2)} of 1. Found by: ${esc(fb)}">Tavily ${x.engine_score.toFixed(2)}</span>`;
  return ls + tv + `<span class="faint small" title="who found it, at which position">${esc(fb)}</span><span class="trust ${esc(x.trust)}" title="${esc(TRUST[x.trust] || x.trust)}: ${esc(x.trust_why)}. Checked from the web address only, not the page's facts.">${esc(TRUST[x.trust] || x.trust)}</span>`;
}
function cardHTML(l) {
  const cls = l.status ? pill(l.status) : "run";
  return `<div class="lc ${cls} ${openCards.has(l.id) ? "open" : ""}" data-lid="${esc(l.id)}"><div class="dot"></div><div class="body">
    <div class="u">${esc(l.id)} · ${esc(l.url)}
      <a class="ext" href="${esc(l.url)}" target="_blank" rel="noopener" title="open the website">↗</a>
      <span class="chev">${openCards.has(l.id) ? "▾" : "▸"}</span></div>
    <div class="meta">
      ${l.engine ? `<span class="eng">${esc(l.engine)}</span>` : ""}
      ${l.src ? srcHTML(l.src) : ""}
      <span class="pill ${cls}">${esc(l.status || "working…")}</span>
      ${l.files ? `<span>${l.files} files</span>` : ""}${l.pages ? `<span>${l.pages} pages</span>` : ""}
      ${l.detail ? `<span>${esc(l.detail)}</span>` : ""}
      ${l.why ? `<div class="why">${l.retried ? esc(l.why) : `picked ${esc(l.chain[0] || l.engine)} because ${esc(l.why)}`}</div>` : ""}
      ${l.hops.map(h => `<div class="why hop">↪ switch: ${esc(h)}</div>`).join("")}
      ${(l.health || []).filter(h => !(h === "empty page" && (l.times.Login || l.hops.length))).map(h => h === "empty page" && /cloudflare/i.test(l.why || "") ? `<span class="pill ok">✓ challenge passed</span>` : `<span class="hb" title="automatic check">⚠ ${esc(h)}</span>`).join("")}
      ${Object.values(l.times).some(s => s) ? `<button type="button" class="clock" title="time per step"><svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
        <span class="tpop">${Object.entries(l.times).filter(([, s]) => s).map(([k, s]) => `<span>${esc(k)}</span><b>${dur(s)}</b>`).join("")}
        <span class="tot">Total</span><b class="tot">${dur(Object.values(l.times).reduce((a, b) => a + b, 0))}</b></span></button>` : ""}
    </div></div></div>`;
}
// clock popup: fixed position so the scrolling list never cuts it; opens upward near the bottom
function placeTpop(k) {
  const p = k.querySelector(".tpop"), r = k.getBoundingClientRect();
  p.style.display = "grid"; const h = p.offsetHeight, w = p.offsetWidth;
  p.style.left = Math.max(8, r.right - w) + "px";
  p.style.top = (r.bottom + 6 + h > innerHeight ? r.top - 6 - h : r.bottom + 6) + "px";
}
document.addEventListener("mouseover", e => { const k = e.target.closest(".clock"); if (k) placeTpop(k); });
document.addEventListener("mouseout", e => { const k = e.target.closest(".clock"); if (k && !k.contains(e.relatedTarget) && !k.classList.contains("open")) k.querySelector(".tpop").style.display = ""; });
document.addEventListener("click", e => { $$(".clock.open").forEach(k => { if (!k.contains(e.target)) { k.classList.remove("open"); k.querySelector(".tpop").style.display = ""; } }); });
const pill = res => {
  const r = (res || "").toLowerCase();
  if (r.includes("ok") || r.includes("downloaded")) return "ok";
  if (r.includes("blocked") || r.includes("dead") || r.includes("refused") || r.includes("http 4") || r.includes("certificate") || r.includes("bot wall")) return "bad";
  return "warn";
};

async function poll() {
  if (!current) return;
  const s = await api("/api/status?name=" + encodeURIComponent(current)).catch(() => null);
  if (!s) { $("#elapsed").textContent = " · server not reachable: start app.py again"; return; }   // server gone: say so instead of a frozen "running"
  if (s.error) return;
  $("#cmd").textContent = "run.py " + s.cmd;
  const log = $("#log"); const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
  log.textContent = s.log || ""; if (atBottom) log.scrollTop = log.scrollHeight;
  $("#elapsed").textContent = `· ${s.seconds}s` + (s.running ? " · running…" : s.stopped ? " · stopped" : " · done");

  const byUrl = {}; (s.report || []).forEach(r => byUrl[r.url] = r);
  const links = parseLog(s.log); links.forEach(l => linkUrl[l.id] = l.url);
  links.forEach(l => { const r = byUrl[l.url]; if (r) { l.status = r.result; l.detail = r.detail; l.running = false; }
                        l.health = (s.health || {})[l.id] || []; l.src = (s.sources || {})[l.id];
                        if (!s.running && !l.status) { l.status = s.stopped ? "stopped" : "not finished"; l.running = false; } });   // no more "working…" once the run has ended
  const html = links.length ? links.map(l => cardHTML(l) + `<div class="ld ${openCards.has(l.id) ? "" : "hidden"}" id="ld-${esc(l.id)}"></div>`).join("") : '<div class="faint">finding links…</div>';
  if (html !== lastCards) {                                         // only redraw when something changed, keep open panels
    $("#linkcards").innerHTML = html; lastCards = html;
    $$("#linkcards .lc").forEach(c => c.onclick = e => { const k = e.target.closest(".clock"); if (k) { k.classList.toggle("open"); if (k.classList.contains("open")) placeTpop(k); return; } if (!e.target.closest("a")) toggleDetail(c.dataset.lid); });
    openCards.forEach(id => { if (detailCache[id]) { const b = $("#ld-" + id); b.innerHTML = detailCache[id].html; b._data = detailCache[id].data; wireDetail(id); } });
  }

  if (fillNext) { fillNext = false; fillForm(s.body || fromRow(histRows[current])); if ($("#proxy").value.includes("***")) $("#proxy").value = ""; }
  if (!s.running) { clearInterval(timer); timer = null; $("#run").disabled = false; $("#stop").classList.add("hidden"); $("#livedot").classList.add("hidden"); showResults(s); loadHistory(); }
}

async function showResults(s) {
  $("#results").classList.remove("hidden");
  const ok = (s.report || []).filter(r => pill(r.result) === "ok").length;
  const bad = (s.report || []).filter(r => pill(r.result) === "bad").length;
  const warn = Object.keys(s.health || {}).length;
  let pages = 0, flinks = 0;                     // inner totals from each link's "N pages, N file links, N files"
  (s.report || []).forEach(r => { const m = (r.detail || "").match(/(\d+) pages?, (\d+) file links?/); if (m) { pages += +m[1]; flinks += +m[2]; } });
  $("#stats").innerHTML = [["Links", (s.report || []).length, "start addresses"], ["Done", ok], ["Blocked / failed", bad],
    ["Pages visited", pages, "start pages plus the linked pages crawled because of depth"], ["File links found", flinks, "PDF / Excel / Word links seen on those pages"],
    ["Files saved", s.files || 0, "file links that downloaded and passed the checks"], ["Health warnings", warn]]
    .map(([k, v, t]) => `<div class="stat" ${t ? `title="${t}"` : ""}><b>${v}</b><span>${k}</span></div>`).join("");
  await loadFiles();
}

const GROUP_LABEL = {clean: "Markdown (+ Gemini)", downloads: "Saved files", pdf: "Page PDFs", raw: "Raw HTML"};
async function loadFiles() {
  const f = await api("/api/files?name=" + encodeURIComponent(current));
  let total = 0, html = "";
  for (const g of ["clean", "downloads", "pdf", "raw"]) {
    const items = f[g] || []; if (!items.length) continue;
    total += items.length;
    html += `<div class="fgroup">${GROUP_LABEL[g]} (${items.length})</div>`;
    html += items.map(it => `<div class="fitem" data-path="${encodeURIComponent(it.path)}" data-text="${it.text ? 1 : 0}" data-name="${esc(it.name)}" data-link="${esc(it.link || "")}">
      <span class="fn">${esc(it.link ? it.link + " / " : "")}${esc(it.name)}</span><span class="fs">${kb(it.size)}</span></div>`).join("");
  }
  $("#filecount").textContent = total ? `· ${total} files` : "";
  $("#filelist").innerHTML = html || '<div class="phint">no files</div>';
  $$("#filelist .fitem").forEach(el => el.onclick = () => openFile(el));
}
function openFile(el) {
  $$("#filelist .fitem").forEach(x => x.classList.remove("on")); el.classList.add("on");
  const path = el.dataset.path, name = el.dataset.name, text = el.dataset.text === "1";
  const url = `/api/file?name=${encodeURIComponent(current)}&path=${path}`;
  const low = name.toLowerCase(), html = /\.html?$/.test(low);
  const bar = `<div class="pbar"><span class="pn">${esc(name)}</span>${html ? `<button class="link" id="srcbtn">View source</button>` : ""}<a href="${url}" target="_blank" rel="noopener">Open in new tab</a><a href="${url}" download>Download</a></div>`;
  const put = inner => $("#preview").innerHTML = bar + `<div class="pbody">${inner}</div>`;
  if (html) {                                     // saved pages render here with their scripts switched off
    const base = linkUrl[el.dataset.link] ? "&base=" + encodeURIComponent(linkUrl[el.dataset.link]) : "";
    const page = `<iframe sandbox="allow-popups allow-popups-to-escape-sandbox" src="${url}&render=1${base}"></iframe>`;
    put(page);
    let src = false;
    $("#srcbtn").onclick = () => {
      src = !src; $("#srcbtn").textContent = src ? "View page" : "View source";
      if (!src) return $("#preview .pbody").innerHTML = page;
      fetch(url + "&preview=1").then(r => r.text()).then(t => $("#preview .pbody").innerHTML = `<pre>${esc(t)}</pre>`);
    };
  } else if (text) {
    fetch(url + "&preview=1").then(r => r.text()).then(t => put(`<pre>${esc(t)}</pre>`));
  } else if (/\.(png|jpg|jpeg|gif|webp)$/.test(low)) {
    put(`<img src="${url}">`);
  } else if (low.endsWith(".pdf")) {
    put(`<iframe src="${url}"></iframe>`);
  } else {
    put(`<div class="phint">This file type has no preview. Use Download.</div>`);
  }
}

// ------------------------------------------------------------------ history
const when = t => { const d = new Date(t * 1000); return d.toLocaleDateString(undefined, {day: "numeric", month: "short", year: "numeric"}) + ", " + d.toLocaleTimeString(undefined, {hour: "2-digit", minute: "2-digit"}); };
const dur = s => s == null ? "?" : s < 60 ? Math.round(s) + " s" : s < 3600 ? Math.floor(s / 60) + " min " + Math.round(s % 60) + " s" : (s / 3600).toFixed(1) + " h";
async function loadHistory() {
  const h = await api("/api/history");
  const runs = h.runs || []; runs.forEach(r => histRows[r.name] = r);
  $("#histcount").textContent = runs.length || "";
  $("#histsum").textContent = runs.length ? `${runs.length} runs` : "";
  $("#histlist").innerHTML = runs.length ? runs.map(r => `
    <div class="hr ${r.name === current ? "cur" : ""} ${(r.failed || []).length ? "hasbad" : ""}" data-row="${esc(r.name)}">
      <div><div class="hin">${esc(r.input || r.name)}</div>
        <div class="hmeta">${r.engine ? `<span class="eng">${esc(r.engine)}</span>` : ""}
          <span>${r.links} links · ${r.ok} ok${(r.failed || []).length ? ` · <b class="badn">${r.failed.length} not ok</b>` : ""} · ${r.files} files</span></div>
        ${(r.failed || []).map(f => `<div class="hfail"><span class="pill ${pill(f.result)}">${esc(f.result)}</span> <b>${esc(f.id)}</b> <span class="lu">${esc(f.url)}</span> <span class="faint">${esc(f.detail)}</span></div>`).join("")}</div>
      <div class="hwhen"><div>${when(r.started)}</div><div class="faint">${r.running ? "still running" : "took " + dur(r.seconds)}</div></div>
      <button class="del" data-del="${esc(r.name)}" ${r.running ? "disabled" : ""} title="Delete this run"><svg class="ic"><use href="#i-trash"/></svg></button>
    </div>`).join("") : '<div class="faint">No runs yet. Your runs will be listed here.</div>';
  $$("[data-row]").forEach(row => row.onclick = e => { if (!e.target.closest(".del")) openRun(row.dataset.row); });
  $$("[data-del]").forEach(b => b.onclick = async () => {
    if (!confirm("Delete this run and all its files?")) return;
    await api("/api/delete", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: b.dataset.del})});
    if (current === b.dataset.del) { current = null; showRun(false); }
    loadHistory();
  });
}
function openRun(name) {
  if (timer) { clearInterval(timer); timer = null; }
  resetCards();
  current = name; fillNext = true;
  showRun(true); $("#results").classList.add("hidden");
  $("#preview").innerHTML = '<div class="phint">Select a file to preview</div>';
  poll(); timer = setInterval(poll, 1200);
  view("live");
  loadHistory();
}
let fillNext = false; const histRows = {}, linkUrl = {};
// runs saved before settings were stored: rebuild what we can from the History row
function fromRow(r) {
  if (!r || !r.from_ui) return null;                   // started from the terminal: nothing to fill in
  const m = r.mode || (/^https?:/.test(r.input) ? "urls" : r.input.toLowerCase().endsWith(".pdf") ? "pdf" : "topic");
  return {mode: m, topic: m === "topic" ? r.input : "", urls: m === "urls" ? r.input.split(/,\s*/) : null, pdf: m === "pdf" ? r.input : "", page_engine: r.engine || "auto"};
}
$("#histrefresh").onclick = loadHistory;
loadHistory();


// ------------------------------------------------------------------ one link: page / text / files / links tried / raw
const fileUrl = (path, extra = "") => `/api/file?name=${encodeURIComponent(current)}&path=${encodeURIComponent(path)}${extra}`;
async function toggleDetail(id) {
  const box = $("#ld-" + id), card = document.querySelector(`.lc[data-lid="${id}"]`);
  if (openCards.has(id)) {
    openCards.delete(id); box.classList.add("hidden"); card.classList.remove("open"); card.querySelector(".chev").textContent = "▸";
    return;
  }
  openCards.add(id); box.classList.remove("hidden"); card.classList.add("open"); card.querySelector(".chev").textContent = "▾";
  box.innerHTML = '<div class="faint pad">loading…</div>';
  box._data = await api(`/api/link?name=${encodeURIComponent(current)}&id=${encodeURIComponent(id)}`);
  drawDetail(id, detailTab[id] || "page");
}
function drawDetail(id, tab) {
  detailTab[id] = tab;
  const box = $("#ld-" + id), d = box._data;
  if (!d) return;
  const F = d.files || {}, n = k => (F[k] || []).length;
  const tried = (d.tried || []).filter(t => t.kind.startsWith("file"));
  const tabs = [["page", "Page"], ["text", `Text (${n("clean")})`], ["files", `Files (${n("downloads")})`],
                ["links", `Links tried (${tried.length})`], ["raw", `Raw (${n("raw") + n("pdf")})`], ["reason", "Reason"]];
  let body = "";
  if (tab === "page") {                          // every page this link visited, one at a time with previous / next
    const pg = [...(F.raw || []).filter(f => /\.html?$/.test(f.name))].sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}));
    const pdf = (F.pdf || [])[0];
    const i = Math.min(d.pageAt || 0, Math.max(pg.length - 1, 0)), h = pg[i];
    if (h) body = `<div class="pnav"><button class="link" data-pg="-1" ${i ? "" : "disabled"}>‹ Previous</button>
        <span>page ${i + 1} of ${pg.length} · <span class="faint">${esc(h.name)}</span></span>
        <button class="link" data-pg="1" ${i < pg.length - 1 ? "" : "disabled"}>Next ›</button></div>
      <iframe class="pv" sandbox="allow-popups allow-popups-to-escape-sandbox" src="${fileUrl(h.path, "&render=1&base=" + encodeURIComponent(d.url))}"></iframe>
      <div class="faint pn2">saved copy of the page (scripts off) · <a href="${esc(d.url)}" target="_blank" rel="noopener">open the live site ↗</a></div>`;
    else if (pdf) body = `<iframe class="pv" src="${fileUrl(pdf.path)}"></iframe>`;
    else body = '<div class="faint pad">No saved page for this link.</div>';
  } else if (tab === "reason") {
    body = `<div class="reason">${(d.reason || []).map(r => `<p class="${r.startsWith("Warning") ? "warnp" : ""}">${esc(r)}</p>`).join("")}</div>`;
  } else if (tab === "text" || tab === "raw") {
    const items = tab === "text" ? (F.clean || []) : [...(F.raw || []), ...(F.pdf || [])];
    body = items.length
      ? `<div class="mini">${items.map((f, i) => `<button class="mf ${i ? "" : "on"}" data-p="${encodeURIComponent(f.path)}" data-t="${f.text ? 1 : 0}" data-n="${esc(f.name)}">${esc(f.name)} <span>${kb(f.size)}</span></button>`).join("")}</div><div class="mprev"></div>`
      : '<div class="faint pad">Nothing here.</div>';
  } else if (tab === "files") {
    const items = F.downloads || [];
    body = items.length
      ? `<table class="ft">${items.map(f => `<tr><td>${esc(f.name)}</td><td class="fs">${kb(f.size)}</td><td><a href="${fileUrl(f.path)}" target="_blank">open</a></td></tr>`).join("")}</table>`
      : '<div class="faint pad">No files downloaded for this link.</div>';
  } else if (tab === "links") {
    body = tried.length
      ? `<table class="ft">${tried.map(t => `<tr><td class="lu"><a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.url)}</a></td><td><span class="pill ${t.status === "ok" ? "ok" : t.status === "duplicate" ? "warn" : "bad"}">${esc(t.status)}</span></td></tr>`).join("")}</table>`
      : '<div class="faint pad">No file links were found on this page.</div>';
    body = '<div class="faint pn2">Every file link (PDF, Excel, Word...) found on the pages this link visited, and what happened when it was downloaded.</div>' + body;
  }
  box.innerHTML = `<div class="dhead"><span class="pill ${pill(d.result)}">${esc(d.result || "")}</span> <span class="faint">${esc(d.detail || "")}</span>
      ${(d.health || []).map(h => `<span class="hb">⚠ ${esc(h)}</span>`).join("")}
      <a class="extbtn" href="${esc(d.url)}" target="_blank" rel="noopener">Open website ↗</a></div>
    <div class="dtabs">${tabs.map(([k, l]) => `<button data-tab="${k}" class="${k === tab ? "on" : ""}">${l}</button>`).join("")}</div>
    <div class="dbody">${body}</div>`;
  detailCache[id] = {html: box.innerHTML, data: d};
  wireDetail(id);
}
function wireDetail(id) {
  const box = $("#ld-" + id);
  box.onclick = e => e.stopPropagation();
  box.querySelectorAll("[data-tab]").forEach(b => b.onclick = () => drawDetail(id, b.dataset.tab));
  box.querySelectorAll("[data-pg]").forEach(b => b.onclick = () => { box._data.pageAt = (box._data.pageAt || 0) + +b.dataset.pg; drawDetail(id, "page"); });
  const btns = box.querySelectorAll(".mf");
  const show = b => {
    btns.forEach(x => x.classList.toggle("on", x === b));
    const url = fileUrl(decodeURIComponent(b.dataset.p)), out = box.querySelector(".mprev"), nm = b.dataset.n.toLowerCase();
    if (/\.html?$/.test(nm)) out.innerHTML = `<iframe class="pv" sandbox="allow-popups allow-popups-to-escape-sandbox" src="${url}&render=1&base=${encodeURIComponent(box._data.url)}"></iframe>`;
    else if (b.dataset.t === "1") fetch(url + "&preview=1").then(r => r.text()).then(t => out.innerHTML = `<pre>${esc(t)}</pre>`);
    else if (nm.endsWith(".pdf")) out.innerHTML = `<iframe class="pv" src="${url}"></iframe>`;
    else out.innerHTML = `<div class="faint pad"><a href="${url}" target="_blank">open file</a></div>`;
  };
  btns.forEach(b => b.onclick = () => show(b));
  if (btns.length) show(box.querySelector(".mf.on") || btns[0]);
}

// ---- Clean text: the pure text corpus, rules and Gemini side by side
let cleanRows = [], cleanGem = null;
const cleanShow = i => {
  const r = cleanRows[i]; if (!r) return;
  document.querySelectorAll("#cleanlist button").forEach((b, j) => b.classList.toggle("on", j === i));
  $("#cplain").textContent = r.text || "(no text)";
  $("#cgem").textContent = r.gemini_text || (cleanGem === false ? "(Gemini was off for this run)"
    : "(No Gemini text for this page. Gemini was on, but it returned nothing: a quota or error at Google, or the run stopped (time limit) before this page was cleaned. See the run log.)");
  $("#cwp").textContent = `${(r.text || "").split(/\s+/).filter(Boolean).length} words`;
  $("#cwg").textContent = r.gemini_text ? `${r.gemini_text.split(/\s+/).filter(Boolean).length} words` : "";
};
$("#cleanbtn").onclick = async () => {
  if (!current) return;
  const d = await api("/api/clean?name=" + encodeURIComponent(current));
  cleanRows = d.pages || []; cleanGem = d.gemini_on;
  $("#cleaninfo").textContent = d.error ? d.error : `${cleanRows.length} pages`;
  $("#cleanjl").href = fileUrl("clean/corpus.jsonl");
  $("#cleanlist").innerHTML = cleanRows.map(r => `<button title="${esc(r.url)}"><b>${esc(r.id)}</b> ${esc((r.title || r.url).slice(0, 70))}</button>`).join("");
  document.querySelectorAll("#cleanlist button").forEach((b, i) => b.onclick = () => cleanShow(i));
  $("#cplain").textContent = $("#cgem").textContent = cleanRows.length ? "" : "No pages in this run.";
  $("#cleandlg").showModal(); cleanShow(0);
};
$("#cleanClose").onclick = () => $("#cleandlg").close();

// ---- Ranking: three separate scores per page — Relevance score (from the search), Authority (who runs the site), E-A-T
const LADDER = ["nothing categorised", "blogs or forums only", "a single news outlet", "reference or 2+ news outlets", "academic or organisation", "government source"];
const PILLAR = {expertise: "Expertise", trust: "Trust"};
const fmt = x => (Math.round(x * 100) / 100).toString();
let rankInfo = null;
$("#rankbtn").onclick = async () => {
  if (!current) return;
  const d = await api("/api/ranking?name=" + encodeURIComponent(current));
  const ps = d.pages || [];
  rankInfo = d.info || null;
  $("#rankinfo").textContent = d.error ? d.error : `${ps.length} page${ps.length === 1 ? "" : "s"}` + (d.topic ? ` for "${d.topic}"` : " · links given directly, so no relevance score");
  const lv = d.ladder ? d.ladder.level : 0;
  $("#ladder").innerHTML = d.ladder ? `<b>Best source for the topic: ${lv}/7</b> <span class="steps">${[1, 2, 3, 4, 5, 6, 7].map(i =>
    `<i class="${i <= lv ? "on" : ""}"></i>`).join("")}</span> <span class="faint">${esc(d.ladder.why)}</span>` : "";
  const lab = rankInfo ? rankInfo.checks : {};
  $("#ranklist").innerHTML = ps.map(p => {
    const rs = p.rank_score == null ? `<span class="sc na" title="${esc(p.rank_why)}">–</span>`
      : `<span class="sc" title="${esc(p.rank_why)}">${p.rank_score.toFixed(2)}</span>`;
    const e = p.eat_parts, c = p.eat_calc;
    // the calculation, as three small boxes and one line with this page's numbers
    const box = (lbl, v, sub) => `<div class="sbox"><span class="slab">${lbl}</span><b>${v}</b><span class="faint">${sub}</span></div>`;
    const of = k => c ? `${c[k][0]} of ${c[k][1]} check${c[k][1] === 1 ? "" : "s"} passed` : "";
    const calc = `<div class="scorerow">
        ${box("Authority", p.authority, esc(p.source))}<span class="op">+</span>
        ${box("Expertise", fmt(e.expertise), of("expertise"))}<span class="op">+</span>
        ${box("Trust", fmt(e.trust), of("trust"))}<span class="op">÷ 3 =</span>
        ${box("E-A-T", p.eat.toFixed(1), "out of 7")}</div>
      <div class="faint small">Expertise and Trust = 7 × checks passed ÷ checks counted. Authority 0–7 by the source tier (see ⓘ). Authority: ${esc(p.source_why)}. Relevance score: ${esc(p.rank_why)}.</div>`;
    // every check in one table
    const rows = Object.entries(p.checks).map(([x, v]) => {
      const always = v.counts === "required", counted = always || v.ok;
      return `<tr class="${v.ok ? "ok" : always ? "no" : "skip"}"><td>${esc((lab[x] || {}).pillar || "")}</td><td>${esc((lab[x] || {}).label || x)}</td>
        <td class="res">${v.ok ? "✓ found" : "✗ not found"}</td><td>${counted ? "yes" : "no"} <span class="faint">${always ? "(always)" : "(only if found)"}</span></td>
        <td class="saw" title="${esc(v.why)}">${esc(v.why)}</td></tr>`;
    }).join("");
    const table = `<table class="ctab"><thead><tr><th>Pillar</th><th>Check</th><th>Result</th><th>Counted</th><th>What we saw</th></tr></thead><tbody>${rows}</tbody></table>`;
    return `<details class="rrow"><summary><span class="rn">${p.rank}</span>
      <span class="scol"><span class="slab">Relevance</span>${rs}</span>
      <span class="scol"><span class="slab">Authority</span><span class="sc t${p.authority}" title="${esc(p.source_why)}">${p.authority}<small>/7</small></span><span class="tcat">${esc(p.source)}</span></span>
      <span class="scol"><span class="slab">E-A-T</span><span class="sc">${p.eat.toFixed(1)}<small>/7</small></span></span>
      <span class="rt"><b>${esc(p.title || p.host)}</b><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a></span></summary>
      <div class="rdet">${calc}${table}<div class="faint small">Checks counted as a <b>${esc(p.source)}</b> page · ${esc(p.id)} by ${esc(p.engine)}</div></div></details>`;
  }).join("") || `<div class="faint">No pages in this run: nothing was saved, so there is nothing to rank.</div>`;
  $("#rankdlg").showModal();
};
$("#rankClose").onclick = () => $("#rankdlg").close();

// ---- Search compare: LangSearch vs Tavily on the same topics, each link scored by both (where possible) and judged by Gemini
function cmpShow(d) {
  if (!d || !d.topics) { $("#cmpOut").innerHTML = ""; return; }
  const f = x => x == null ? "–" : x;
  const sc = (v, why) => v == null ? `<span class="faint" title="${why}">–</span>` : (+v).toFixed(2);
  $("#cmpOut").innerHTML = `<div class="faint small">${esc(d.made || "")}</div>` + d.topics.map(t => t.error ? `<h3>${esc(t.topic)}</h3><div class="faint">${esc(t.error)}</div>` :
    `<h3>${esc(t.topic)}</h3>${t.note ? `<div class="tag warn">${esc(t.note)}</div>` : ""}
    <table class="ctab cmpsum"><thead><tr><th></th><th>Links</th><th>Jina score, average</th><th>Tavily score, average</th></tr></thead><tbody>
      <tr><td><b>Jina's list</b></td><td>${t.jina_list.found}</td><td>${f(t.jina_list.jina_avg)}</td><td class="faint">Tavily cannot score these</td></tr>
      <tr><td><b>Tavily's list</b></td><td>${t.tavily_list.found}</td><td>${f(t.tavily_list.jina_avg)}</td><td>${f(t.tavily_list.tavily_avg)}</td></tr></tbody></table>
    <div class="faint small">Found by both: ${t.both} · on Tavily's links the two scores agree ${f(t.agreement_on_tavily_links)} (Spearman, 1 = same order, 0 = unrelated)</div>
    <table class="ctab"><thead><tr><th>Link</th><th>Found by</th><th>Jina score</th><th>Tavily score</th></tr></thead><tbody>` +
    t.links.map(l => `<tr><td class="saw"><a href="${esc(l.url)}" target="_blank" rel="noopener" title="${esc(l.snippet || "")}">${esc(l.title || l.url)}</a><div class="faint small">${esc(l.url)}</div></td>
      <td>${Object.entries(l.found_by).map(([e, p]) => `${e === "jina" ? "Jina" : "Tavily"} #${p}`).join("<br>")}</td>
      <td>${sc(l.jina, "Jina reranker did not answer")}</td><td>${sc(l.tavily, "Tavily cannot score a link it did not find")}</td></tr>`).join("") + `</tbody></table>`).join("");
}
$("#cmpbtn").onclick = async () => {
  if (!$("#cmpTopics").value.trim()) {
    if ($("#topic") && $("#topic").value.trim()) $("#cmpTopics").value = $("#topic").value.trim();
  }
  $("#cmpMsg").textContent = ""; $("#cmpdlg").showModal();
  try { cmpShow(await api("/api/compare_search")); } catch (e) {}
};
$("#cmpClose").onclick = () => $("#cmpdlg").close();
$("#cmpInfoBtn").onclick = () => $("#cmpHow").classList.toggle("hidden");
$("#cmpRun").onclick = async () => {
  const topics = $("#cmpTopics").value.split("\n").map(t => t.trim()).filter(Boolean).slice(0, 5);
  if (!topics.length) { $("#cmpMsg").textContent = "type one topic per line"; return; }
  $("#cmpRun").disabled = true; $("#cmpMsg").textContent = `comparing ${topics.length} topic${topics.length > 1 ? "s" : ""}, about 20 seconds each...`;
  let d;
  try { d = await api("/api/compare_search", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({topics})}); }
  catch (e) { d = {error: "server not reachable"}; }
  $("#cmpRun").disabled = false; $("#cmpMsg").textContent = d.error ? d.error : "done";
  if (!d.error) cmpShow(d);
};
// (i): its own window — Authority on the left, E-A-T on the right
$("#rankInfoBtn").onclick = () => {
  if (!rankInfo) return;
  const cats = rankInfo.categories, merged = [];
  for (const c of cats) merged.push({...c, sites: [...c.sites]});   // one row per tier, same scores side by side
  $("#riAuth").innerHTML = merged.map(c => `<tr title="${c.sites.length ? "Examples: " + esc(c.sites.slice(0, 12).join(", ")) : ""}"><td class="sc t${c.score}">${c.score}</td>` +
    `<td><b>${esc(c.name)}</b></td><td class="faint">${esc(c.what)}</td></tr>`).join("");
  $("#riHow").textContent = rankInfo.from_page || "";
  const kinds = Object.keys(rankInfo.profiles), ks = Object.keys(rankInfo.checks);
  $("#riEatHead").innerHTML = `<tr><th>Check</th>${kinds.map(k => `<th>${esc(k)}</th>`).join("")}</tr>`;
  let last = "";
  $("#riEat").innerHTML = ks.map(k => {
    const ck = rankInfo.checks[k], head = ck.pillar !== last ? `<tr class="pil"><td colspan="${kinds.length + 1}">${ck.pillar}</td></tr>` : "";
    last = ck.pillar;
    return head + `<tr><td>${esc(ck.label)}</td>${kinds.map(n => { const v = rankInfo.profiles[n][k];
      return `<td class="pc ${v === "required" ? "al" : "if"}">${v === "required" ? "always" : "if found"}</td>`; }).join("")}</tr>`;
  }).join("");
  $("#rankinfodlg").showModal();
};
$("#riClose").onclick = () => $("#rankinfodlg").close();

// ---- Blocker test: what stands between us and each site, and which engine gets through
$("#blkBtn").onclick = async () => {
  const urls = $("#urls").value.split(/\s+/).filter(u => /^https?:\/\//.test(u)).slice(0, 10);
  $("#blkMsg").hidden = false;
  if (!urls.length) { $("#blkMsg").textContent = "put one or more web addresses in the box first (or press Blocker sites)"; return; }
  $("#blkBtn").disabled = true; $("#blkMsg").textContent = `testing ${urls.length} site${urls.length > 1 ? "s" : ""}, about 20 seconds each...`;
  let d;
  try { d = await api("/api/blockers", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({urls})}); }
  catch (e) { d = {error: "server not reachable"}; }
  $("#blkBtn").disabled = false; $("#blkMsg").textContent = d.error ? d.error : "done, see the report"; $("#blkMsg").hidden = false;
  if (d.error) return;
  $("#blkinfo").textContent = `${d.sites.length} site${d.sites.length > 1 ? "s" : ""} · ● found  ○ not found · hover a dot for the detail and the fix`;
  const cols = d.sites[0] ? d.sites[0].checks.map(c => c.name) : [];
  const short = {"robots.txt": "robots.txt", "Plain request": "Plain request", "Bot protection service": "Bot protection", "Access denied (401/403)": "Denied 401/403",
    "Rate limit (429)": "Rate limit 429", "Browser refused": "Browser refused", "Cloudflare check page": "Cloudflare", "CAPTCHA": "CAPTCHA", "Login wall": "Login",
    "Region block": "Region", "Cookie banner": "Cookie banner", "Needs JavaScript": "JavaScript", "Loads more as you scroll": "Scroll loading",
    "Content in iframes": "Iframes", "Downloads behind buttons": "Download buttons", "Browser visit": "Browser visit"};
  const all = [...new Set(d.sites.flatMap(s => s.checks.map(c => c.name)))].filter(n => cols.includes(n) || n === "Browser visit" || n === "Plain request");
  const vcls = v => /^open$/.test(v) ? "ok" : /open|Scrapling|login|stealth/.test(v) ? "mid" : "bad";
  $("#blklist").innerHTML = `<div class="blkwrap"><table class="blkm"><thead><tr><th>Site</th><th>Verdict</th><th>Engine</th>${all.map(n => `<th><span>${esc(short[n] || n)}</span></th>`).join("")}</tr></thead><tbody>` +
    d.sites.map(s => `<tr><td class="bsite"><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(new URL(s.url).host)}</a><span class="faint">${s.seconds}s</span></td>
      <td><span class="vd ${vcls(s.verdict)}">${esc(s.verdict)}</span></td><td class="beng">${esc(s.engine)}</td>` +
      all.map(n => { const c = s.checks.find(x => x.name === n);
        return !c ? `<td class="dot"></td>` : `<td class="dot ${c.found ? "on" : ""}" title="${esc(n + ": " + c.detail + (c.fix ? "\nFix: " + c.fix : ""))}">${c.found ? "●" : "○"}</td>`; }).join("") +
      `</tr>`).join("") + `</tbody></table></div>`;
  $("#blkdlg").showModal();
};
$("#blkClose").onclick = () => $("#blkdlg").close();

// ---- (i) next to Search engine: what LangSearch and the metasearch (ddgs) really do
$("#metaInfo").onclick = e => { e.preventDefault(); $("#metadlg").showModal(); };
$("#metaClose").onclick = () => $("#metadlg").close();

// ---- Site logins: one username and password per site, encrypted on this PC; the page never gets a password back
const logShow = d => {
  $("#loglist").innerHTML = (d.sites || []).map(s => `<div class="lgrow"><b>${esc(s.site)}</b><span>${esc(s.user)}</span><span class="faint">password saved</span>
    <button class="link" data-del="${esc(s.site)}">Remove</button></div>`).join("") || `<div class="faint">No site logins yet.</div>`;
  $("#loginsMsg").textContent = (d.sites || []).length ? `${d.sites.length} saved` : "";
  document.querySelectorAll("#loglist [data-del]").forEach(b => b.onclick = async () => {
    logShow(await api("/api/logins/delete", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({site: b.dataset.del})}));
  });
};
$("#loginsBtn").onclick = async () => {
  const d = await api("/api/logins"); logShow(d);
  $("#logStore").textContent = `Kept encrypted with ${d.store}: only your user account on this PC can read them. Passwords are never shown again, never logged and never saved in a run folder.`;
  $("#logMsg").textContent = ""; $("#logdlg").showModal();
};
$("#logForm").onsubmit = async e => {
  e.preventDefault();
  const body = {site: $("#lg_site").value.trim(), user: $("#lg_user").value.trim(), password: $("#lg_pass").value};
  $("#lg_pass").value = "";                                       // not kept in the page
  const d = await api("/api/logins", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  if (d.error) { $("#logMsg").textContent = d.error; return; }
  $("#lg_site").value = $("#lg_user").value = ""; $("#logMsg").textContent = `saved for ${d.saved}`; logShow(d);
};
$("#logClose").onclick = () => $("#logdlg").close();
api("/api/logins").then(logShow).catch(() => {});

// (i) next to a setting: shows its explanation below it
document.querySelectorAll("[data-tip]").forEach(b => b.onclick = e => { e.preventDefault(); $("#" + b.dataset.tip).classList.toggle("hidden"); });
