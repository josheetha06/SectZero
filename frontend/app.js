/* SectorZero - frontend */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let S = null;                 // public session state from the server
let view = "home";
const ui = {
  selected: [], anchor: null, focus: 6,      // disk block selection
  hits: new Set(), hitList: [], lastSearch: null, searchMode: "text",
  entry: null, volume: 1, showDeleted: true,  // files view
  hl: null,                                   // selector highlighted by the guide / demo
};
const tut = { min: false, readBrief: false, openedLocker: false };
const mentorUI = { open: false, level: "hint", busy: false, status: null };

/* ================= API ================= */
async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = typeof data.detail === "string" ? data.detail : "Request failed";
    toast(msg, true);
    throw new Error(msg);
  }
  return data;
}
const sapi = (method, sub, body) => api(method, `/api/session/${S.sid}${sub}`, body);

function setState(st) {
  S = st;
  try { localStorage.setItem("sectorzero.sid", S.sid); } catch (e) { /* storage unavailable */ }
  renderChrome();
  render();
}

function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), 4500);
}

/* ================= chrome ================= */
function renderChrome() {
  const has = !!S;
  $("#caseChip").innerHTML = has ? `
    <span class="t">${esc(S.title)}</span>
    <span class="m">${esc(S.code)}</span>
    <span class="diff ${S.difficulty}">${esc(S.difficulty)}</span>
    ${S.adversarial ? '<span class="diff hard">suspect fights back</span>' : ""}
    ${S.mode !== "free" ? `<span class="m">· ${S.mode}</span>` : ""}
    ${S.submitted ? '<span class="m">· submitted</span>' : ""}` : "";
  $("#bFiles").textContent = has ? S.entries.filter((e) => e.status === "deleted").length + " deleted" : "";
  $("#bLocker").textContent = has && S.locker.length ? S.locker.length : "";
  $("#bTimeline").textContent = has && S.timeline.length ? S.timeline.length : "";
  $("#hintBtn").hidden = $("#submitBtn").hidden = $("#mentorBtn").hidden = !has;
  if (has) {
    $("#hintBtn").textContent = `Hint (−${S.hint_penalty} pts)`;
    $("#hintBtn").disabled = S.submitted || S.hints_left === 0;
    $("#submitBtn").disabled = S.submitted;
  }
  document.querySelectorAll("#nav button").forEach((b) => { if (b.dataset.view !== "home") b.disabled = !has; });
  renderGuide();
  renderMentor();
}

setInterval(() => {
  if (!S) { $("#timer").textContent = ""; return; }
  if (S.submitted && S.report) { $("#timer").textContent = `${S.report.duration_min} min`; return; }
  const s = Math.max(0, Math.floor((Date.now() - new Date(S.started).getTime()) / 1000));
  $("#timer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}, 1000);

document.querySelectorAll("#nav button").forEach((b) => b.addEventListener("click", () => go(b.dataset.view)));
function go(v) {
  view = v;
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === v));
  render();
  $("#main").scrollTop = 0;
}

function render() {
  const m = $("#main");
  if (!S && view !== "home") view = "home";
  ({ home: renderHome, brief: renderBrief, disk: renderDisk, files: renderFiles, locker: renderLocker, timeline: renderTimeline, report: renderReport })[view](m);
  applyHighlight();
  renderGuide();
}

function applyHighlight() {
  document.querySelectorAll(".hl").forEach((el) => el.classList.remove("hl"));
  if (!ui.hl) return;
  const el = document.querySelector(ui.hl);
  if (el) { el.classList.add("hl"); el.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
}
function highlight(sel) { ui.hl = sel; applyHighlight(); }

/* ================= Home ================= */
function renderHome(m) {
  m.innerHTML = `
  <div class="home">
    <div class="home-hero">
      <h3>SectorZero · Digital forensics training</h3>
      <h1>Practise recovering deleted evidence on a fake computer, and get scored automatically.</h1>
      <p>Trainee investigators can't practise on real crime data. SectorZero invents a crime, builds a fake hard disk where it happened, and lets trainees recover the deleted files and rebuild what happened. Because the tool wrote the story, it knows the right answers and can grade every attempt.</p>
      <div class="cta">
        <button class="btn primary" id="hDemo">&#9654; Watch the 90-second demo</button>
        <button class="btn" id="hTut">Try the guided tutorial</button>
        <button class="btn" id="hFree">Start a practice case</button>
        ${S ? `<button class="btn ghost" id="hCont">Continue ${esc(S.code)} →</button>` : ""}
      </div>
    </div>

    <h3>How it works</h3>
    <div class="flow">
      <div class="flow-step"><div class="n">STEP 1</div><b>Invent a crime</b>
        <p>Each case gets a new story: a data leak or an invoice fraud, with a suspect, times and devices.</p>
        <div class="mini-tl" style="margin-top:12px"><b>09:00</b> logs on<br><b>09:21</b> plugs in USB<br><b>09:38</b> deletes file</div></div>
      <div class="flow-step"><div class="n">STEP 2</div><b>Build a fake disk</b>
        <p>The story is written onto a simulated disk. Some files are deleted, some hidden, some have faked dates.</p>
        <div class="flow-art">${"AAFFXFAAFXFFAAFUUU".split("").map((c) => `<i class="cl ${c}"></i>`).join("")}</div></div>
      <div class="flow-step"><div class="n">STEP 3</div><b>Trainee investigates</b>
        <p>Recover the deleted files, spot the faked dates, find hidden data, and put the events in order.</p>
        <div class="mini-tl" style="margin-top:12px">?RION_Spec.docx → <b>recovered</b><br>Handover.docx → <b>date faked</b></div></div>
      <div class="flow-step"><div class="n">STEP 4</div><b>Automatic score</b>
        <p>The work is checked against the answer key: files recovered, dates, timeline order, false alarms.</p>
        <div style="margin-top:12px" class="big-score">87<span class="muted" style="font-size:13px"> / 100</span></div></div>
    </div>

    <div class="home-cols">
      <div class="card"><h3>What a trainee practises</h3>
        <ul>
          <li><b>Recovering deleted files</b>, including files split into pieces or with no name left</li>
          <li><b>Spotting faked timestamps</b> by comparing file dates with the dates stored inside documents</li>
          <li><b>Finding hidden data</b> outside the normal partition</li>
          <li><b>Rebuilding a timeline</b> from logs, browser history and documents</li>
          <li><b>Weighing evidence</b>: corroboration, manipulation risk and relevance</li>
          <li><b>Beating anti-forensics</b>: a suspect who plants fake evidence and clears logs</li>
          <li><b>Using real tools</b>: every case exports as a real disk image for Autopsy, FTK Imager and The Sleuth Kit</li>
        </ul></div>
      <div class="card"><h3>How the score is worked out</h3>
        <table class="ref">
          <tr><td>File recovery · 35%</td><td>How much of each deleted file was brought back, byte for byte</td></tr>
          <tr><td>Metadata · 20%</td><td>Correct file names, and faked dates caught</td></tr>
          <tr><td>Timeline · 35%</td><td>Events found, in the right order, at the right time</td></tr>
          <tr><td>False alarms · 10%</td><td>Wrong evidence or events count against you</td></tr>
        </table></div>
    </div>
    <div class="home-cols" style="margin-top:14px">
      <div class="card"><h3>Evidence DNA</h3>
        <p class="small">Every recovered item gets a profile. The tool measures the facts, and the trainee makes the judgements, which are graded. It teaches <b>how</b> to decide whether evidence can be trusted, rather than saying so.</p>
        <table class="ref small">
          <tr><td>Measured facts</td><td>Origin · Timestamp consistency · Metadata · SHA-256 &amp; integrity · Relationships with other evidence</td></tr>
          <tr><td>Trainee judgements</td><td>Independent corroboration · Manipulation risk · Causal relevance</td></tr>
        </table></div>
      <div class="card"><h3>AI mentor, not an answer machine</h3>
        <p class="small">The mentor works only from what the trainee has found. It never sees the answer key and never rules on whether a piece of evidence is genuine. Every reply is checked on the server.</p>
        <ul class="small"><li>Correlate evidence and find connections</li><li>Spot contradictions in the trainee's own work</li><li>Test a hypothesis: what supports it, what refutes it</li><li>Suggest how to corroborate an item</li><li>Challenge assumptions behind their judgements</li><li>Guide the next step: a nudge, a hint or an explanation</li></ul></div>
    </div>
  </div>`;
  $("#hDemo").addEventListener("click", startDemo);
  $("#hTut").addEventListener("click", startTutorial);
  $("#hFree").addEventListener("click", () => openNewCase());
  if ($("#hCont")) $("#hCont").addEventListener("click", () => go("brief"));
}

/* ================= Briefing ================= */
async function openImageGuide() {
  const info = await sapi("GET", "/disk-image/info");
  const off = info.partition.start_sector, hid = info.hidden.start_sector;
  showModal(`
    <div class="modal-head"><div><h2 style="margin:0">Open the case in real forensic tools</h2>
      <div class="muted small mono">${esc(info.filename)} · ${(info.size / 1048576).toFixed(0)} MiB · SHA-256 ${info.sha256}</div></div>
      <span class="spacer"></span><button class="icon-btn" data-close style="font-size:18px">✕</button></div>
    <div class="modal-body">
      <p class="small">First, check the SHA-256 of the downloaded file matches the one above. That's the first step of any chain of custody.</p>
      <table class="ref small">
        <tr><td>Disk layout</td><td>Sector size ${info.sector_size} bytes. Partition 1 (FAT16, label SECTORZERO) starts at sector <b>${off}</b>. A second, hidden FAT16 volume starts at sector <b>${hid}</b>. It is <b>not</b> in the partition table.</td></tr>
        <tr><td>Autopsy</td><td>New Case → Add Data Source → <i>Disk Image or VM File</i> → choose the .img. Deleted files appear with a red X. Check <i>Unallocated space</i> for files whose entries were wiped.</td></tr>
        <tr><td>FTK Imager</td><td>File → Add Evidence Item → <i>Image File</i> → choose the .img. Expand the partition. Deleted files are marked, and you can export them.</td></tr>
        <tr><td>The Sleuth Kit</td><td><code>mmls ${esc(info.filename)}</code> shows the partition and the unallocated tail.<br>
          <code>fls -r -o ${off} ${esc(info.filename)}</code> lists files, including deleted ones (marked <code>*</code>).<br>
          <code>icat -o ${off} ${esc(info.filename)} &lt;inode&gt;</code> extracts a file.<br>
          <code>fls -r -o ${hid} ${esc(info.filename)}</code> opens the hidden volume.</td></tr>
        <tr><td>Carving</td><td>Run <code>blkls -o ${off}</code> for the free space, then search it for signatures like <code>%PDF</code>, <code>#AUDITLOG</code> or <code>#EVTLOG</code>, or use a carver such as PhotoRec or Scalpel.</td></tr>
      </table>
      <p class="muted small" style="margin-top:10px">Real clusters are 512 bytes (the app shows 64-byte blocks), so files that are split in this case are padded to span several clusters. The story, names, dates and hidden data are the same. Grading stays in the app: record what you find here.</p>
    </div>
    <div class="modal-foot"><button class="btn primary" id="imgDl2">Download disk image</button><button class="btn" data-close>Close</button></div>`);
  $("#imgDl2").addEventListener("click", downloadImage);
}

function downloadImage() {
  const a = document.createElement("a");
  a.href = `/api/session/${S.sid}/disk-image`;
  a.download = `${S.code}.img`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast("Downloading the disk image (16 MiB)…");
}

function renderBrief(m) {
  setTimeout(() => {
    if ($("#imgDl")) $("#imgDl").addEventListener("click", downloadImage);
    if ($("#imgHow")) $("#imgHow").addEventListener("click", openImageGuide);
  });
  m.innerHTML = `
  <div class="view-head"><div><h1>${esc(S.title)}</h1><p class="muted">Case ${esc(S.code)} · ${esc(S.difficulty)} · seed ${S.seed} (the same seed always rebuilds the same case)</p></div></div>
  <div class="stack">
    <div class="brief-hero">
      <div class="card"><h3>What happened</h3>${S.brief.map((p) => `<p>${esc(p)}</p>`).join("")}</div>
      <div class="card"><h3>The seized computer</h3>
        <dl class="kv">
          <dt>Suspect</dt><dd>${esc(S.suspect.name)}</dd><dt>Account</dt><dd>${esc(S.suspect.user)}</dd>
          <dt>Computer</dt><dd>${esc(S.suspect.host)}</dd><dt>Company</dt><dd>${esc(S.suspect.company)}</dd>
          <dt>Disk size</dt><dd>${S.disk.total} blocks × ${S.disk.cluster_size} bytes</dd>
        </dl></div>
    </div>
    ${S.adversarial ? `<div class="hint-box"><b>This suspect knows forensics.</b> They may have planted fake documents that look perfectly consistent, or cleared logs. Don't trust anything just because it agrees with itself: check who wrote it, and whether independent evidence backs it up.</div>` : ""}
    <div class="card"><h3>Your tasks</h3><ol class="obj">${S.objectives.map((o) => `<li>${esc(o)}</li>`).join("")}</ol></div>
    <div class="card how-to"><h3>Where to do what</h3>
      <table class="ref">
        <tr><td>02 · Files</td><td>The file list, including deleted files (shown in red). Select one to recover it or check its dates.</td></tr>
        <tr><td>03 · Disk blocks</td><td>The raw disk, block by block. Find files that have no name left by searching for their signature, then rebuild them.</td></tr>
        <tr><td>04 · Evidence locker</td><td>Everything you've recovered. Open a file to read it and see the dates stored inside it.</td></tr>
        <tr><td>05 · Timeline</td><td>Put what happened in order. Use the <span class="add-tl">+</span> buttons next to log lines to add events.</td></tr>
        <tr><td>06 · Score report</td><td>Submit when you're done to see your score and the real story.</td></tr>
      </table></div>
    ${CONFIG.disk_image ? `<div class="card"><h3>Practise in professional tools</h3>
      <p class="small" style="margin-bottom:10px">Download this exact case as a real disk image (raw <code>.img</code>, FAT16 with an MBR partition table) and investigate it in <b>Autopsy</b>, <b>FTK Imager</b> or <b>The Sleuth Kit</b>. Deleted entries, wiped entries, split files, faked dates and the hidden volume are all real on-disk structures.</p>
      <div class="row"><button class="btn primary" id="imgDl">Download disk image</button><button class="btn" id="imgHow">How to open it</button></div></div>` : ""}
    ${S.hints.length ? `<div class="card"><h3>Hints used</h3>${S.hints.map((h) => `<div class="hint-box">${esc(h)}</div>`).join("")}</div>` : ""}
  </div>`;
}

/* ================= Disk blocks ================= */
function parseSpec(spec) {
  const out = [];
  for (const part of String(spec).split(/[,\s]+/)) {
    if (!part) continue;
    const m = part.match(/^(\d+)(?:-(\d+))?$/);
    if (!m) return null;
    const a = +m[1], b = m[2] !== undefined ? +m[2] : a;
    const step = b >= a ? 1 : -1;
    for (let c = a; step > 0 ? c <= b : c >= b; c += step) out.push(c);
  }
  return out;
}
function compact(list) {
  const parts = [];
  for (let i = 0; i < list.length; ) {
    let j = i;
    while (j + 1 < list.length && list[j + 1] === list[j] + 1) j++;
    parts.push(i === j ? `${list[i]}` : `${list[i]}-${list[j]}`);
    i = j + 1;
  }
  return parts.join(", ");
}
const REGION = { B: "disk header", D: "file table", A: "in use by a file", F: "free space (may hold deleted data)", U: "outside the partition" };
const PRESETS = [["%PDF", "text", "PDF start"], ["%%EOF", "text", "PDF end"], ["504B0304", "hex", "Word/ZIP start"], ["FFD8FF", "hex", "Photo start"], ["FFD9", "hex", "Photo end"], ["#AUDITLOG", "text", "Audit log"], ["#BROWSERHIST", "text", "Browser history"], ["#EVTLOG", "text", "Event log"], ["HVOL", "text", "Hidden volume"]];

function renderDisk(m) {
  const d = S.disk;
  let cells = "";
  for (let r = 0; r < d.total / 16; r++) {
    cells += `<div class="rl">${r * 16}</div>`;
    for (let c = r * 16; c < r * 16 + 16; c++) {
      const code = d.map[c];
      cells += `<div class="cl ${code}" data-c="${c}" title="Block ${c}: ${REGION[code]}${d.owners[c] ? " (" + esc(d.owners[c]) + ")" : ""}"></div>`;
    }
  }
  m.innerHTML = `
  <div class="view-head"><div><h1>Disk blocks</h1><p class="muted">The whole fake disk, split into ${d.total} small blocks of ${d.cluster_size} bytes (forensics calls them <i>clusters</i>).</p></div></div>
  <div class="explain"><b>Why this matters:</b> deleting a file doesn't erase its data. The block is just marked "free". If a deleted file has no name left in the file list, you can still find it here: <b>1</b> search for its signature, <b>2</b> select its blocks in order, <b>3</b> rebuild the file.</div>
  <div class="disk-wrap">
    <div class="card">
      <div class="disk-grid" id="grid">${cells}</div>
      <div class="legend">
        <span><i class="cl B"></i>Disk header</span><span><i class="cl D"></i>File table</span>
        <span><i class="cl A"></i>In use</span><span><i class="cl F"></i>Free (deleted data can hide here)</span>
        <span><i class="cl U"></i>Outside partition</span><span><i class="cl F hit"></i>Search match</span>
      </div>
      <p class="muted small" style="margin:8px 0 0">${TOUCH ? "Tap blocks to add or remove them, in order. You can also type a range like 156-174 below." : "Click a block to see its bytes. Ctrl-click adds one block, Shift-click adds a range."}</p>
    </div>
    <div class="stack">
      <div class="card" id="searchCard">
        <h3>1 · Find files by signature</h3>
        <p class="muted small">Every file type starts with known bytes. A PDF, for example, starts with <code>%PDF</code>. Pick a type or type your own text.</p>
        <div class="presets" style="margin-bottom:8px">${PRESETS.map(([p, mo, l]) => `<button class="btn sm" data-p="${esc(p)}" data-mo="${mo}" title="Search for ${esc(p)}">${esc(l)}</button>`).join("")}</div>
        <div class="row">
          <input id="sPat" placeholder="or search any text, e.g. a phrase" style="flex:1;min-width:160px" class="mono">
          <div class="seg" style="width:110px"><button data-m="text" class="${ui.searchMode === "text" ? "active" : ""}">Text</button><button data-m="hex" class="${ui.searchMode === "hex" ? "active" : ""}">Hex</button></div>
          <button class="btn" id="sGo">Search</button>
        </div>
        <div id="hits" style="margin-top:10px"></div>
      </div>
      <div class="card" id="carveCard">
        <h3>2 · Rebuild a file from blocks</h3>
        <div class="form-grid">
          <span class="muted small">Blocks, in order</span><input id="cSpec" class="mono" placeholder="e.g. 40-43, 97" value="${esc(compact(ui.selected))}">
          <span class="muted small">Name it</span><input id="cName" placeholder="e.g. invoice.pdf">
          <span></span><label class="check"><input type="checkbox" id="cTrim" checked> Stop at the file's end marker</label>
        </div>
        <div class="row" style="margin-top:10px">
          <button class="btn primary" id="cGo" ${S.submitted ? "disabled" : ""}>Rebuild file</button>
          <button class="btn ghost" id="cClear">Clear selection</button>
        </div>
      </div>
      <div class="card">
        <div class="row" style="margin-bottom:8px"><h3 style="margin:0">3 · Raw bytes of block</h3>
          <button class="icon-btn" id="hPrev" title="Previous block">◀</button><input id="hAt" class="mono" style="width:64px" value="${ui.focus}"><button class="icon-btn" id="hNext" title="Next block">▶</button>
          <span class="spacer"></span>
          <button class="btn sm" id="mountBtn" ${S.submitted || S.mounted ? "disabled" : ""} title="Use this if the block you're viewing starts with a volume header (HVOL)">${S.mounted ? `Hidden volume "${esc(S.hvol_label)}" is open` : "Open hidden volume at this block"}</button>
        </div>
        <div class="hex" id="hex">Loading…</div>
      </div>
    </div>
  </div>`;

  paintGrid(); renderHits(); loadHex();

  $("#grid").addEventListener("click", (e) => {
    const el = e.target.closest(".cl");
    if (!el) return;
    const c = +el.dataset.c;
    if (e.shiftKey && ui.anchor !== null) {
      const step = c >= ui.anchor ? 1 : -1;
      for (let x = ui.anchor + step; step > 0 ? x <= c : x >= c; x += step) if (!ui.selected.includes(x)) ui.selected.push(x);
    } else if (e.ctrlKey || e.metaKey || TOUCH) {
      ui.selected = ui.selected.includes(c) ? ui.selected.filter((x) => x !== c) : [...ui.selected, c];
    } else {
      ui.selected = ui.selected.length === 1 && ui.selected[0] === c ? [] : [c];
    }
    ui.anchor = c; ui.focus = c;
    $("#cSpec").value = compact(ui.selected); $("#hAt").value = c;
    paintGrid(); loadHex();
  });
  $("#cSpec").addEventListener("input", (e) => {
    const list = parseSpec(e.target.value);
    if (list) { ui.selected = list.filter((c) => c >= 0 && c < S.disk.total); paintGrid(); }
  });
  m.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
    ui.searchMode = b.dataset.m;
    m.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("active", x === b));
  }));
  m.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => {
    $("#sPat").value = b.dataset.p; ui.searchMode = b.dataset.mo;
    m.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("active", x.dataset.m === ui.searchMode));
    doSearch();
  }));
  $("#sGo").addEventListener("click", doSearch);
  $("#sPat").addEventListener("keydown", (e) => e.key === "Enter" && doSearch());
  $("#cClear").addEventListener("click", () => { ui.selected = []; $("#cSpec").value = ""; paintGrid(); });
  $("#cGo").addEventListener("click", carveNow);
  $("#mountBtn").addEventListener("click", mountNow);
  const step = (dlt) => { ui.focus = Math.min(S.disk.total - 1, Math.max(0, ui.focus + dlt)); $("#hAt").value = ui.focus; paintGrid(); loadHex(); };
  $("#hPrev").addEventListener("click", () => step(-1));
  $("#hNext").addEventListener("click", () => step(1));
  $("#hAt").addEventListener("change", (e) => { ui.focus = Math.min(S.disk.total - 1, Math.max(0, +e.target.value || 0)); paintGrid(); loadHex(); });
}

async function carveNow() {
  const r = await sapi("POST", "/carve", { clusters: $("#cSpec").value, name: $("#cName").value, trim: $("#cTrim").checked });
  toast(`Rebuilt "${r.item.name}" (${r.item.type}, ${r.item.size} bytes). It's in the Evidence locker.`);
  setState(r.state);
}
async function mountNow() {
  const st = await sapi("POST", "/mount", { cluster: ui.focus });
  toast(`Hidden volume "${st.hvol_label}" opened. Its files now appear under Files.`);
  ui.volume = 2;
  setState(st);
}

function paintGrid() {
  const grid = $("#grid");
  if (!grid) return;
  grid.querySelectorAll(".cl").forEach((el) => {
    const c = +el.dataset.c;
    const idx = ui.selected.indexOf(c);
    el.classList.toggle("sel", idx >= 0);
    el.classList.toggle("focus", c === ui.focus);
    el.classList.toggle("hit", ui.hits.has(c));
    el.innerHTML = idx >= 0 && ui.selected.length > 1 ? `<span class="ord">${idx + 1}</span>` : "";
  });
}

async function doSearch() {
  const pattern = $("#sPat").value;
  if (!pattern) return;
  const r = await sapi("POST", "/search", { pattern, mode: ui.searchMode });
  ui.hitList = r.hits;
  ui.hits = new Set(r.hits.map((h) => h.cluster));
  ui.lastSearch = pattern;
  renderHits(); paintGrid();
}
function renderHits() {
  const el = $("#hits");
  if (!el) return;
  if (!ui.lastSearch) { el.innerHTML = ""; return; }
  el.innerHTML = `<div class="muted small" style="margin-bottom:6px">${ui.hitList.length ? `Found <code>${esc(ui.lastSearch)}</code> in ${ui.hitList.length} place${ui.hitList.length === 1 ? "" : "s"} (red corners on the map). Click one to view it.` : `No matches for <code>${esc(ui.lastSearch)}</code>.`}</div>
    <div class="hits">${ui.hitList.map((h) => `<span class="hit-chip" data-c="${h.cluster}" title="block ${h.cluster}, byte ${h.offset}">block ${h.cluster}</span>`).join("")}</div>`;
  el.querySelectorAll(".hit-chip").forEach((h) => h.addEventListener("click", () => {
    ui.focus = +h.dataset.c; $("#hAt").value = ui.focus; paintGrid(); loadHex();
  }));
}

async function loadHex() {
  const el = $("#hex");
  if (!el) return;
  const rows = await sapi("GET", `/clusters?start=${ui.focus}&count=3`);
  el.innerHTML = rows.map((cl) => `
    <div class="cl-head">Block ${cl.cluster} · ${REGION[S.disk.map[cl.cluster]]}${S.disk.owners[cl.cluster] ? " · " + esc(S.disk.owners[cl.cluster]) : ""}</div>
    ${cl.rows.map((r, i) => `<div><span class="off">${(cl.offset + i * 16).toString(16).padStart(6, "0")}</span>  ${r.hex}  <span class="asc">${esc(r.ascii)}</span></div>`).join("")}`).join("");
}

/* ================= Files ================= */
function renderFiles(m) {
  const vols = S.mounted ? [1, 2] : [1];
  if (!vols.includes(ui.volume)) ui.volume = 1;
  const list = S.entries
    .filter((e) => e.volume === ui.volume && (ui.showDeleted || e.status !== "deleted"))
    .sort((a, b) => (a.status === b.status ? 0 : a.status === "deleted" ? -1 : 1) || (a.path + a.name).localeCompare(b.path + b.name));
  const sel = S.entries.find((e) => e.id === ui.entry);
  m.innerHTML = `
  <div class="view-head"><div><h1>Files</h1><p class="muted">Every file the disk's file table knows about, including deleted ones.</p></div></div>
  <div class="explain">Deleted files are <b style="color:var(--danger)">red</b>, and the first letter of their name was wiped (shown as <code>?</code>). Select one to recover it. Also check the dates: a file "created" long before the incident may have had its dates faked.</div>
  <div class="split">
    <div class="card flush">
      <div class="row" style="padding:0 12px;border-bottom:1px solid var(--line)">
        <div class="tabs" style="margin:0;border:0">
          ${vols.map((v) => `<button data-v="${v}" class="${ui.volume === v ? "active" : ""}">${v === 1 ? "Main partition" : `Hidden volume · ${esc(S.hvol_label)}`}</button>`).join("")}
        </div>
        <span class="spacer"></span>
        <label class="check"><input type="checkbox" id="showDel" ${ui.showDeleted ? "checked" : ""}> Show deleted</label>
      </div>
      <div style="max-height:calc(100vh - 270px);overflow:auto">
      <table class="t">
        <thead><tr><th>Name</th><th style="text-align:right">Size</th><th>Created</th><th>Modified</th><th>Accessed</th><th></th></tr></thead>
        <tbody>
          ${list.map((e) => `
            <tr class="click ${e.id === ui.entry ? "selected" : ""}" data-id="${e.id}">
              <td><span class="status-dot ${e.status}"></span><span class="mono ${e.status === "deleted" ? "name-del" : ""}">${esc(e.name)}</span>
                ${e.restored_name ? `<span class="restored"> → ${esc(e.restored_name)}</span>` : ""}
                <div class="sub-path" title="${esc(e.path)}">${esc(e.path)}</div></td>
              <td class="mono nw" style="text-align:right">${e.size} B</td>
              <td class="mono nw">${esc(e.created)}</td><td class="mono nw">${esc(e.modified)}</td><td class="mono nw">${esc(e.accessed)}</td>
              <td class="nw">${e.status === "deleted" ? '<span class="pill bad">deleted</span>' : ""}${e.flag && e.flag.tampered ? ' <span class="pill flag">dates faked?</span>' : ""}</td>
            </tr>`).join("") || `<tr><td colspan="6" class="empty">No files</td></tr>`}
        </tbody>
      </table>
      </div>
    </div>
    <div class="detail">${sel ? entryDetail(sel) : `<div class="card empty">Select a file to see its details.</div>`}</div>
  </div>`;

  m.querySelectorAll("[data-v]").forEach((b) => b.addEventListener("click", () => { ui.volume = +b.dataset.v; ui.entry = null; render(); }));
  $("#showDel").addEventListener("change", (e) => { ui.showDeleted = e.target.checked; render(); });
  m.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", () => {
    ui.entry = tr.dataset.id;
    render();
    // on a phone the details sit below the list, so bring them into view
    if (matchMedia("(max-width: 760px)").matches && !document.body.classList.contains("demo-running")) $(".detail").scrollIntoView({ behavior: "smooth", block: "start" });
  }));
  if (sel) bindEntryDetail(sel);
}

function entryDetail(e) {
  const deleted = e.status === "deleted";
  const tsRow = (label, v) => `<dt>${label}</dt><dd>${esc(v)} <button class="icon-btn add-tl" data-tl="${esc(v)}" data-lbl="${label}" title="Add this time to the timeline">+</button></dd>`;
  return `<div class="card">
    <div class="row"><span class="status-dot ${e.status}"></span><h2 class="mono" style="margin:0;word-break:break-all">${esc(e.name)}</h2></div>
    <div class="muted small mono" style="word-break:break-all">${esc(e.path)}</div>
    <dl class="kv">
      <dt>Status</dt><dd>${deleted ? '<span class="pill bad">deleted</span>' : '<span class="pill ok">present</span>'} ${e.volume === 2 ? '<span class="pill">hidden volume</span>' : ""}</dd>
      <dt>Size</dt><dd>${e.size} bytes</dd>
      <dt>Starts at block</dt><dd>${e.first_cluster}</dd>
      <dt>Blocks used</dt><dd>${deleted ? '<span class="muted">unknown (wiped on delete)</span>' : esc(e.clusters)}</dd>
      ${tsRow("Created", e.created)}${tsRow("Modified", e.modified)}${tsRow("Accessed", e.accessed)}
    </dl>
    ${deleted ? `
      <h3>Recover this file</h3>
      <p class="note">Type the full original name. Guess the missing first letter from the rest of the name. Recovery reads the blocks from block ${e.first_cluster} onward. If the file was split into pieces, part of it may come back as garbage, and you'll need to rebuild the rest in <b>Disk blocks</b>.</p>
      <div class="row" style="margin:8px 0 14px"><input id="rName" class="mono" style="flex:1" value="${esc(e.restored_name || e.name)}"><button class="btn primary" id="undel" ${S.submitted ? "disabled" : ""}>Recover file</button></div>
    ` : `
      <div class="row" style="margin:4px 0 14px"><button class="btn" id="openE">Open</button><button class="btn" id="exportE" ${S.submitted ? "disabled" : ""}>Copy to evidence locker</button><button class="btn ghost" id="showDisk">Show blocks</button></div>
    `}
    <h3>Are these dates genuine?</h3>
    <p class="muted small" style="margin-bottom:6px">Open the file and look at its <b>Metadata</b> tab. If the date stored inside the file disagrees with the dates above, the file's dates were probably faked.</p>
    <label class="check" style="margin:4px 0 8px"><input type="checkbox" id="tFlag" ${e.flag && e.flag.tampered ? "checked" : ""}> The dates look faked</label>
    <div class="row"><input id="tTime" class="mono" style="flex:1" placeholder="real created time, e.g. 2026-03-14 09:33:10" value="${esc((e.flag && e.flag.corrected) || "")}"><button class="btn" id="tSave" ${S.submitted ? "disabled" : ""}>Save</button></div>
  </div>`;
}

function bindEntryDetail(e) {
  document.querySelectorAll(".detail [data-tl]").forEach((b) => b.addEventListener("click", () =>
    openEventModal({ time: b.dataset.tl, subject: e.restored_name || e.name, source: `${e.restored_name || e.name} (${b.dataset.lbl.toLowerCase()} date)` })));
  if (e.status === "deleted") {
    $("#undel").addEventListener("click", async () => {
      const r = await sapi("POST", "/undelete", { entry_id: e.id, restored_name: $("#rName").value });
      toast(`Recovered "${r.item.name}". Open it in the Evidence locker to check it came back intact.`);
      setState(r.state);
    });
  } else {
    $("#openE").addEventListener("click", () => openViewer(`/entry/${e.id}`, { entry: e }));
    $("#exportE").addEventListener("click", async () => {
      const r = await sapi("POST", "/export", { entry_id: e.id });
      toast(`"${r.item.name}" copied to the Evidence locker`);
      setState(r.state);
    });
    $("#showDisk").addEventListener("click", () => { ui.selected = parseSpec(e.clusters) || []; ui.focus = e.first_cluster; go("disk"); });
  }
  $("#tSave").addEventListener("click", async () => {
    const st = await sapi("POST", "/flag", { entry_id: e.id, tampered: $("#tFlag").checked, corrected: $("#tTime").value });
    toast($("#tFlag").checked ? "Saved: dates marked as faked" : "Flag removed");
    setState(st);
  });
}

/* ================= Viewer modal ================= */
const TS_RE = /^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)/;
const RISK_LABELS = { low: "Low", medium: "Medium", high: "High" };
const REL_LABELS = { central: "Central", supporting: "Supporting", unrelated: "Unrelated" };
const MARK = { diff: '<span class="mk diff" title="Disagreement">≠</span>', same: '<span class="mk same" title="Agrees">=</span>', note: '<span class="mk note">·</span>' };

async function openViewer(sub, ctx = {}) {
  const v = await sapi("GET", sub);
  const itemId = ctx.item ? ctx.item.id : null;
  if (itemId) tut.openedLocker = true;
  let dna = itemId ? await sapi("GET", `/locker/${itemId}/dna`) : null;
  let tab = ctx.tab || "text";
  const form = dna ? {
    risk: dna.assess.risk || null, relevance: dna.assess.relevance || null,
    corr: new Set(dna.assess.corroborated_by || []), reason: dna.assess.reason || "",
    real_time: (S.entries.find((e) => dna.item.origin === "entry " + e.id) || {}).flag?.corrected || "",
  } : null;

  const dnaHtml = () => {
    const d = dna;
    const others = S.locker.filter((i) => i.id !== itemId);
    const relIds = new Set(d.relationships.filter((r) => r.kind === "locker").map((r) => r.id));
    const ts = d.timestamps;
    return `
    <div class="dna-note">Strands <b>1–5</b> are facts the tool measured from what you can see. Strands <b>6–8</b> are <b>your judgement</b>. The tool never decides whether evidence can be trusted, and your judgements are graded.</div>
    <div class="strand" data-s="1"><div class="sn">1</div><div class="sb"><h4>Origin</h4>
      <div>${esc(d.origin.method)}${d.origin.path ? ` · <span class="mono small">${esc(d.origin.path)}</span>` : ""}</div>
      <div class="muted small">Blocks ${esc(d.origin.blocks)}. ${esc(d.origin.note)}</div></div></div>
    <div class="strand" data-s="2"><div class="sn">2</div><div class="sb"><h4>Timestamp consistency</h4>
      ${ts.fs ? `<div class="kv3"><span>File system</span><span class="mono">created ${esc(ts.fs.created)}</span><span class="mono">modified ${esc(ts.fs.modified)}</span><span class="mono">accessed ${esc(ts.fs.accessed)}</span></div>` : ""}
      ${ts.embedded.length ? `<div class="kv3"><span>Inside the file</span>${ts.embedded.map((m) => `<span class="mono">${esc(m.field.replace(" (embedded)", "").replace(" (EXIF)", ""))} ${esc(m.time)}</span>`).join("")}</div>` : ""}
      <ul class="checks">${ts.checks.map((c) => `<li>${MARK[c.state]} ${esc(c.text)}</li>`).join("")}</ul></div></div>
    <div class="strand" data-s="3"><div class="sn">3</div><div class="sb"><h4>Metadata</h4>
      ${d.metadata.length ? `<div class="meta-grid">${d.metadata.map((m) => `<span class="muted">${esc(m.field)}</span><span class="mono">${esc(m.value)}</span>`).join("")}</div>` : '<div class="muted small">No metadata stored inside this item.</div>'}</div></div>
    <div class="strand" data-s="4"><div class="sn">4</div><div class="sb"><h4>SHA-256 &amp; integrity</h4>
      <div class="mono small" style="word-break:break-all">${d.integrity.sha256}</div>
      <div class="muted small">A fingerprint of this content. If even one byte changes, the fingerprint changes.</div>
      <ul class="checks">${d.integrity.checks.map((c) => `<li>${MARK[c.state]} ${esc(c.label)}: ${esc(c.value)}</li>`).join("")}</ul></div></div>
    <div class="strand" data-s="5"><div class="sn">5</div><div class="sb"><h4>Relationships</h4>
      ${d.relationships.length ? d.relationships.map((r) => `<div class="rel"><b class="mono">${esc(r.name)}</b> <span class="muted small">${r.kind === "locker" ? "in your locker" : "live file, not in your locker yet"} · ${esc(r.direction)}${r.count > 1 ? ` (${r.count} lines)` : ""}</span>
        ${r.lines.map((l) => `<div class="mono small rel-line">${esc(l)}</div>`).join("")}</div>`).join("")
        : '<div class="muted small">Nothing you can see mentions this item by name yet.</div>'}</div></div>

    <div class="judge-head">Your judgement</div>
    <div class="strand judge" data-s="6"><div class="sn">6</div><div class="sb"><h4>Independent corroboration</h4>
      <div class="muted small" style="margin-bottom:6px">Which other items in your locker independently confirm what this one shows?</div>
      ${others.length ? others.map((o) => `<label class="check corr"><input type="checkbox" data-corr="${o.id}" ${form.corr.has(o.id) ? "checked" : ""}> <span class="mono">${esc(o.name)}</span>${relIds.has(o.id) ? ' <span class="pill">mentions it</span>' : ""}</label>`).join("")
        : '<div class="muted small">No other items in your locker yet.</div>'}</div></div>
    <div class="strand judge" data-s="7"><div class="sn">7</div><div class="sb"><h4>Manipulation risk</h4>
      <div class="muted small" style="margin-bottom:6px">How likely is it that this item was altered or planted?</div>
      <div class="seg" id="fRisk">${Object.entries(RISK_LABELS).map(([k, l]) => `<button data-k="${k}" class="${form.risk === k ? "active" : ""}">${l}</button>`).join("")}</div>
      ${form.risk === "high" && d.origin.path ? `<div class="row" style="margin-top:8px"><span class="muted small">Real time, if you can tell</span><input id="fReal" class="mono" style="flex:1" placeholder="YYYY-MM-DD HH:MM:SS" value="${esc(form.real_time)}"></div>` : ""}</div></div>
    <div class="strand judge" data-s="8"><div class="sn">8</div><div class="sb"><h4>Causal relevance</h4>
      <div class="muted small" style="margin-bottom:6px">What part does it play in the incident?</div>
      <div class="seg" id="fRel">${Object.entries(REL_LABELS).map(([k, l]) => `<button data-k="${k}" class="${form.relevance === k ? "active" : ""}">${l}</button>`).join("")}</div></div></div>
    <div class="sb" style="margin:10px 0 0 34px"><textarea id="fReason" rows="2" style="width:100%;font-family:var(--sans)" placeholder="Your reasoning: which facts support your judgement?">${esc(form.reason)}</textarea>
      <div class="row" style="margin-top:8px"><button class="btn primary" id="fSave" ${S.submitted ? "disabled" : ""}>Save judgement</button>
      <button class="btn ghost" id="fAsk">Ask the mentor how to corroborate this</button></div></div>`;
  };

  const draw = () => {
    const item = itemId ? S.locker.find((i) => i.id === itemId) : null;
    const hasTimes = v.text.split("\n").some((l) => TS_RE.test(l));
    const body = tab === "dna" && dna ? dnaHtml()
      : tab === "text"
      ? `${hasTimes ? '<p class="muted small">Each line with a time has a <span class="add-tl">+</span> button (on hover) that adds it to your timeline.</p>' : ""}
         <div class="textview">${v.text.split("\n").map((ln) => {
          const m = ln.match(TS_RE);
          return `<div class="ln">${m ? `<button class="icon-btn add-tl" data-t="${esc(m[1])}" data-line="${esc(ln)}" title="Add to timeline">+</button>` : '<span style="flex:none;width:22px"></span>'}<span>${esc(ln) || "&nbsp;"}</span></div>`;
        }).join("")}</div>`
      : tab === "hex"
      ? `<div class="hex" style="max-height:55vh">${v.hex.map((r) => `<div><span class="off">${r.off.toString(16).padStart(6, "0")}</span>  ${r.hex.padEnd(47, " ")}  <span class="asc">${esc(r.ascii)}</span></div>`).join("")}${v.size > 2048 ? '<div class="muted">… first 2 KB shown</div>' : ""}</div>`
      : v.metadata.length
      ? `<p class="muted small">Information stored <b>inside</b> the file. Tools that fake file dates often forget to change these.</p>
         <table class="t"><thead><tr><th>Field</th><th>Value</th><th></th></tr></thead><tbody>${v.metadata.map((f) => `<tr><td>${esc(f.field)}</td><td class="mono">${esc(f.value)}</td><td>${f.time ? `<button class="icon-btn add-tl" data-t="${esc(f.time)}" data-line="${esc(f.field + ": " + f.value)}" title="Add to timeline">+</button>` : ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">No information stored inside this file.</div>`;
    const tabs = [["text", "Content"], ["hex", "Raw bytes"], ["metadata", `Metadata (${v.metadata.length})`]];
    if (dna) tabs.push(["dna", "Evidence DNA"]);
    showModal(`
      <div class="modal-head"><div style="min-width:0"><h2 class="mono" style="margin:0;word-break:break-all">${esc(v.name)}</h2>
        <div class="muted small">${esc(v.type)} · ${v.size} bytes${v.clusters ? ` · from blocks ${esc(v.clusters)}` : ""}</div>
        <div class="muted small mono" style="word-break:break-all" title="A fingerprint of the file's content">SHA-256 ${v.sha256}</div></div>
        <span class="spacer"></span><button class="icon-btn" data-close style="font-size:18px" title="Close">✕</button></div>
      <div class="modal-body" id="vBody">
        <div class="tabs">${tabs.map(([t, l]) => `<button data-tab="${t}" class="${t === tab ? "active" : ""}">${l}</button>`).join("")}</div>
        ${body}
      </div>
      <div class="modal-foot">
        ${item ? `<label class="check" style="margin-right:auto"><input type="checkbox" id="vRel" ${item.relevant ? "checked" : ""} ${S.submitted ? "disabled" : ""}> This is evidence for the case</label>` : ""}
        ${!dna && !itemId ? '<span class="muted small" style="margin-right:auto">Copy this file to the Evidence locker to see its Evidence DNA.</span>' : ""}
        <button class="btn" data-close>Close</button>
      </div>`);
    const md = $("#modal");
    md.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.tab; draw(); }));
    md.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("click", () =>
      openEventModal({ time: b.dataset.t, source: v.name, note: b.dataset.line }, () => openViewer(sub, { ...ctx, tab }))));
    const rel = $("#vRel");
    if (rel) rel.addEventListener("change", async () => { setState(await sapi("POST", `/locker/${item.id}/relevant`, { relevant: rel.checked })); });
    if (tab === "dna" && dna) {
      md.querySelectorAll("[data-corr]").forEach((c) => c.addEventListener("change", () => { c.checked ? form.corr.add(c.dataset.corr) : form.corr.delete(c.dataset.corr); }));
      const keep = () => { form.reason = $("#fReason").value; if ($("#fReal")) form.real_time = $("#fReal").value; };
      md.querySelectorAll("#fRisk button").forEach((b) => b.addEventListener("click", () => { keep(); form.risk = b.dataset.k; draw(); }));
      md.querySelectorAll("#fRel button").forEach((b) => b.addEventListener("click", () => { keep(); form.relevance = b.dataset.k; draw(); }));
      $("#fSave").addEventListener("click", async () => {
        keep();
        const st = await sapi("POST", `/locker/${itemId}/assess`, { risk: form.risk, relevance: form.relevance, corroborated_by: [...form.corr], reason: form.reason, real_time: form.real_time || null });
        setState(st);
        dna = await sapi("GET", `/locker/${itemId}/dna`);
        toast("Judgement saved");
        draw();
      });
      $("#fAsk").addEventListener("click", () => { closeModal(); mentorUI.task = "corroborate"; mentorUI.item = itemId; openMentor(); });
    }
  };
  draw();
  renderGuide();
}

function showModal(html, narrow = false) {
  const md = $("#modal");
  md.className = "modal" + (narrow ? " narrow" : "");
  md.innerHTML = html;
  $("#modalBg").hidden = false;
  md.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
}
function closeModal() { $("#modalBg").hidden = true; $("#modal").innerHTML = ""; }
$("#modalBg").addEventListener("mousedown", (e) => { if (e.target.id === "modalBg") closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#modalBg").hidden && !demo.on) closeModal(); });

/* ================= Timeline event modal ================= */
const EVENT_LABELS = {
  LOGON: "Logged on", LOGOFF: "Logged off", FILE_CREATED: "File created", FILE_MODIFIED: "File edited", FILE_ACCESSED: "File opened",
  FILE_COPIED: "File copied", FILE_DELETED: "File deleted", USB_CONNECTED: "USB plugged in", USB_DISCONNECTED: "USB removed",
  WEB_SEARCH: "Web search", WEB_VISIT: "Website visited", CLOUD_UPLOAD: "Uploaded online", PROGRAM_RUN: "Program run", TIMESTAMP_ALTERED: "Dates faked",
  LOG_CLEARED: "Log cleared",
};

function openEventModal(pre = {}, back = null) {
  if (S.submitted) { toast("This case is already submitted", true); return; }
  showModal(`
    <div class="modal-head"><h2 style="margin:0">Add to timeline</h2><span class="spacer"></span><button class="icon-btn" data-close style="font-size:18px">✕</button></div>
    <div class="modal-body">
      ${pre.note ? `<div class="note mono" style="margin-bottom:12px;word-break:break-all">${esc(pre.note)}</div>` : ""}
      <div class="form-grid">
        <span class="muted small">When</span><input id="eTime" class="mono" value="${esc(pre.time || "")}" placeholder="YYYY-MM-DD HH:MM:SS">
        <span class="muted small">What happened</span><select id="eType"><option value="">Choose…</option>${S.event_types.map((t) => `<option value="${t}" ${pre.type === t ? "selected" : ""}>${EVENT_LABELS[t] || t}</option>`).join("")}</select>
        <span class="muted small">To what / whom</span><input id="eSubj" value="${esc(pre.subject || "")}" placeholder="file name, USB device, user, search words, website…">
        <span class="muted small">Found in</span><input id="eSrc" value="${esc(pre.source || "")}" placeholder="which file showed you this">
      </div>
    </div>
    <div class="modal-foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="eSave">Add event</button></div>`, true);
  $("#eType").focus();
  $("#eSave").addEventListener("click", async () => {
    if (!$("#eType").value) { toast("Choose what happened", true); return; }
    const st = await sapi("POST", "/timeline", { time: $("#eTime").value, type: $("#eType").value, subject: $("#eSubj").value, source: $("#eSrc").value, note: pre.note || "" });
    toast("Added to timeline");
    setState(st);
    if (back) back(); else closeModal();
  });
}

/* ================= Evidence locker ================= */
function renderLocker(m) {
  m.innerHTML = `
  <div class="view-head"><div><h1>Evidence locker</h1><p class="muted">Everything you've recovered, rebuilt or copied.</p></div></div>
  <div class="explain">Open each item's <b>Evidence DNA</b> to see the facts about it (where it came from, whether its dates agree, which files mention it), then record your judgement: how risky, how relevant, and what corroborates it. Unrelated or broken items marked as evidence count as false alarms.</div>
  <div class="card flush">
    <table class="t">
      <thead><tr><th>Evidence</th><th>Name</th><th>Type</th><th>How you got it</th><th>Your DNA judgement</th><th title="A fingerprint of the content">SHA-256</th><th></th></tr></thead>
      <tbody>
      ${S.locker.map((it) => `
        <tr>
          <td><input type="checkbox" data-rel="${it.id}" ${it.relevant ? "checked" : ""} ${S.submitted ? "disabled" : ""}></td>
          <td class="mono">${esc(it.name)}</td>
          <td>${esc(it.type)}</td>
          <td class="small">${{ undelete: "recovered", carve: "rebuilt from blocks", export: "copied", "hidden volume": "from hidden volume" }[it.source] || esc(it.source)}<div class="muted mono">blocks ${esc(it.clusters)}</div></td>
          <td class="small">${it.assess ? `${it.assess.risk ? `risk <b>${RISK_LABELS[it.assess.risk]}</b>` : ""}${it.assess.relevance ? ` · ${REL_LABELS[it.assess.relevance]}` : ""}<div class="muted">${(it.assess.corroborated_by || []).length} corroborating</div>` : '<span class="muted">not assessed</span>'}</td>
          <td class="mono small muted" title="${it.sha256}">${it.sha256.slice(0, 12)}…</td>
          <td class="nw"><button class="btn sm" data-view="${it.id}">Open</button> <button class="btn sm" data-dna="${it.id}">DNA</button> <button class="icon-btn" data-del="${it.id}" title="Remove" ${S.submitted ? "disabled" : ""}>✕</button></td>
        </tr>`).join("") || `<tr><td colspan="7" class="empty">Nothing here yet. Recover deleted files in <b>Files</b>, or rebuild files in <b>Disk blocks</b>.</td></tr>`}
      </tbody>
    </table>
  </div>`;
  m.querySelectorAll("[data-rel]").forEach((c) => c.addEventListener("change", async () => setState(await sapi("POST", `/locker/${c.dataset.rel}/relevant`, { relevant: c.checked }))));
  m.querySelectorAll("button[data-view]").forEach((b) => b.addEventListener("click", () => openViewer(`/locker/${b.dataset.view}`, { item: { id: b.dataset.view } })));
  m.querySelectorAll("button[data-dna]").forEach((b) => b.addEventListener("click", () => openViewer(`/locker/${b.dataset.dna}`, { item: { id: b.dataset.dna }, tab: "dna" })));
  m.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", async () => setState(await sapi("DELETE", `/locker/${b.dataset.del}`))));
}

/* ================= Timeline ================= */
function renderTimeline(m) {
  m.innerHTML = `
  <div class="view-head"><div><h1>Timeline</h1><p class="muted">What happened, in order.</p></div>
    <span class="spacer"></span><button class="btn primary" id="addEv" ${S.submitted ? "disabled" : ""}>Add event</button></div>
  <div class="explain">Open the logs and recovered files, then press <span class="add-tl">+</span> next to any line or date to add it here. Say what happened and to what (a file, a USB drive, a website). The list sorts itself by time.</div>
  ${S.timeline.length ? `<div class="card flush"><table class="t tl">
    <thead><tr><th>#</th><th>When</th><th>What happened</th><th>To what / whom</th><th>Found in</th><th></th></tr></thead>
    <tbody>${S.timeline.map((e, i) => `<tr>
      <td class="mono muted">${i + 1}</td>
      <td class="time">${esc(e.time)}</td>
      <td class="type">${esc(EVENT_LABELS[e.type] || e.type)}</td>
      <td class="mono" style="word-break:break-all">${esc(e.subject) || '<span class="muted">-</span>'}</td>
      <td class="small">${esc(e.source)}${e.note ? `<div class="muted mono" style="word-break:break-all">${esc(e.note)}</div>` : ""}</td>
      <td><button class="icon-btn" data-del="${e.id}" title="Remove" ${S.submitted ? "disabled" : ""}>✕</button></td>
    </tr>`).join("")}</tbody></table></div>`
    : `<div class="card empty">No events yet.</div>`}`;
  $("#addEv").addEventListener("click", () => openEventModal());
  m.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", async () => setState(await sapi("DELETE", `/timeline/${b.dataset.del}`))));
}

/* ================= Score report ================= */
function renderReport(m) {
  const r = S.report;
  if (!r) {
    m.innerHTML = `
    <div class="view-head"><div><h1>Score report</h1><p class="muted">Submit when you're done. The tool compares your work with the answer key it created for this case.</p></div></div>
    <div class="grid2">
      <div class="card"><h3>How you're scored</h3>
        <table class="ref">
          <tr><td>File recovery · 35%</td><td>How much of each deleted or hidden file you brought back, byte for byte</td></tr>
          <tr><td>Metadata · 20%</td><td>Correct file names restored, faked dates caught, and the real times found</td></tr>
          <tr><td>Timeline · 35%</td><td>Events found, in the right order, at the right time</td></tr>
          <tr><td>False alarms · 10%</td><td>Evidence or events that aren't part of the incident</td></tr>
          <tr><td>Hints</td><td>−${S.hint_penalty} points each (used: ${S.hints_used})</td></tr>
        </table></div>
      <div class="card"><h3>Your progress</h3>
        <dl class="kv"><dt>Files in locker</dt><dd>${S.locker.length}</dd><dt>Marked as evidence</dt><dd>${S.locker.filter((i) => i.relevant).length}</dd>
        <dt>Names restored</dt><dd>${S.entries.filter((e) => e.restored_name).length}</dd><dt>Dates flagged</dt><dd>${S.entries.filter((e) => e.flag && e.flag.tampered).length}</dd>
        <dt>Timeline events</dt><dd>${S.timeline.length}</dd><dt>Hidden volume</dt><dd>${S.mounted ? "found" : "not found"}</dd></dl>
        <button class="btn primary" style="margin-top:14px" id="subNow">Submit for grading</button>
      </div>
    </div>`;
    $("#subNow").addEventListener("click", submitCase);
    return;
  }
  const metric = (label, v, w, sub) => `<tr><td>${label}${sub ? `<div class="muted small">${sub}</div>` : ""}</td><td class="w">${Math.round(w * 100)}%</td>
    <td style="width:40%"><div class="bar"><i style="width:${v}%"></i></div></td><td class="v">${v}</td></tr>`;
  const d = r.details;
  m.innerHTML = `
  <div class="view-head"><div><h1>Score report: ${esc(r.title)}</h1><p class="muted">${esc(S.code)} · ${r.duration_min} min · ${r.actions} actions · AI mentor questions: ${r.mentor_questions || 0}</p></div>
    <span class="spacer"></span><button class="btn" id="again">Start a new case</button></div>
  <div class="stack">
    <div class="card score-hero">
      <div><h3>Final score</h3><div class="score-num">${r.total}</div><div class="score-grade">out of 100 · grade ${r.grade}</div></div>
      <div><table class="metrics">
          ${metric("File recovery", r.metrics.recovery, r.weights.recovery, "how much of the deleted data came back")}
          ${metric("Metadata", r.metrics.metadata, r.weights.metadata, `names restored and faked dates caught`)}
          ${metric("Timeline", r.metrics.timeline, r.weights.timeline, `${d.timeline_recall}% of events found, ${d.timeline_order}% in the right order`)}
          ${metric("False alarms", r.metrics.false_positive, r.weights.false_positive, `${r.metrics.fp_rate}% of what you submitted was wrong`)}
        </table>
        <p class="muted small" style="margin:10px 0 0">Weighted score ${r.raw}${r.hint_penalty ? `, minus ${r.hint_penalty} for hints` : ""} = <b style="color:var(--text)">${r.total}</b></p></div>
    </div>
    <div class="card"><h3>What really happened (the answer key)</h3>${r.narrative.map((p) => `<p>${esc(p)}</p>`).join("")}</div>
    <div class="card flush"><div class="card-head"><h3>Files you had to recover</h3></div>
      <table class="t"><thead><tr><th>File</th><th>How it was hidden</th><th>Best possible</th><th>You got</th></tr></thead><tbody>
      ${d.files.map((f) => `<tr><td class="mono">${esc(f.name)}<div class="muted small">${esc(f.path)}</div></td><td>${esc(f.fate)}</td><td class="mono">${f.max_recoverable}%</td>
        <td><span class="pill ${f.score >= 90 ? "ok" : f.score > 0 ? "flag" : "bad"}">${f.score}%</span></td></tr>`).join("")}
      </tbody></table></div>
    <div class="grid2">
      <div class="card flush"><div class="card-head"><h3>File names</h3></div>
        <table class="t"><thead><tr><th>Shown as</th><th>Real name</th><th>Yours</th></tr></thead><tbody>
        ${d.names.map((n) => `<tr><td class="mono name-del">${esc(n.shown)}</td><td class="mono">${esc(n.truth)}</td><td class="mono">${n.yours ? `<span class="pill ${n.correct ? "ok" : "bad"}">${esc(n.yours)}</span>` : '<span class="muted">not restored</span>'}</td></tr>`).join("")}
        </tbody></table></div>
      <div class="card flush"><div class="card-head"><h3>Faked dates and planted evidence</h3></div>
        <table class="t"><thead><tr><th>File</th><th>Really manipulated?</th><th>You</th><th>Real time</th></tr></thead><tbody>
        ${d.tamper.map((t) => `<tr><td class="mono">${esc(t.name)}</td><td>${t.tampered ? `<span class="pill flag">${esc(t.kind || "yes")}</span>` : '<span class="pill">no</span>'}</td>
          <td>${t.flagged ? `<span class="pill ${t.tampered ? "ok" : "bad"}">flagged</span>` : '<span class="pill bad">missed</span>'}</td>
          <td class="mono small">${t.true_time ? `${esc(t.true_time)}<div class="muted">yours: ${esc(t.your_time || "-")}</div>` : "-"}</td></tr>`).join("")}
        </tbody></table></div>
    </div>
    <div class="card flush"><div class="card-head"><h3>The real timeline</h3></div>
      <table class="t"><thead><tr><th>When</th><th>What happened</th><th>Evidence</th><th>You</th></tr></thead><tbody>
      ${d.timeline.map((e) => `<tr><td class="mono nw">${esc(e.time)}</td><td>${esc(e.description)}<div class="muted small mono">${esc(EVENT_LABELS[e.type] || e.type)} · ${esc(e.subject)}</div></td>
        <td class="small">${esc(e.source)}</td>
        <td class="nw">${e.found ? `<span class="pill ${e.delta_s !== null && e.delta_s <= 120 ? "ok" : "flag"}">${e.delta_s !== null && e.delta_s <= 120 ? "found" : `found, ${Math.round((e.delta_s || 0) / 60)} min off`}</span>` : '<span class="pill bad">missed</span>'}</td></tr>`).join("")}
      </tbody></table></div>
    ${d.dna && d.dna.length ? `<div class="card flush"><div class="card-head"><h3>Your Evidence DNA judgements</h3></div>
      <table class="t"><thead><tr><th>Item</th><th>Your risk</th><th>Actually altered?</th><th>Your relevance</th><th>Actually part of it?</th><th>Corroborating</th></tr></thead><tbody>
      ${d.dna.map((x) => `<tr><td class="mono">${esc(x.name)}</td>
        <td>${x.risk ? `<span class="pill ${x.risk_ok ? "ok" : "bad"}">${RISK_LABELS[x.risk]}</span>` : '<span class="muted">-</span>'}</td><td>${x.truth_manipulated ? "yes" : "no"}</td>
        <td>${x.relevance ? `<span class="pill ${x.relevance_ok ? "ok" : "bad"}">${REL_LABELS[x.relevance]}</span>` : '<span class="muted">-</span>'}</td><td>${x.truth_relevant ? "yes" : "no"}</td>
        <td class="mono">${x.corroborated}</td></tr>`).join("")}
      </tbody></table></div>` : ""}
    ${d.extra_events.length || d.fp_items.length ? `<div class="card"><h3>False alarms</h3>
      ${d.fp_items.map((n) => `<div class="small">Evidence: <span class="mono">${esc(n)}</span> <span class="muted">(unrelated, or not recovered properly)</span></div>`).join("")}
      ${d.extra_events.map((e) => `<div class="small">Event: <span class="mono">${esc(e.time)} ${esc(EVENT_LABELS[e.type] || e.type)} ${esc(e.subject)}</span> <span class="muted">(didn't happen)</span></div>`).join("")}
    </div>` : ""}
  </div>`;
  $("#again").addEventListener("click", () => openNewCase());
}

/* In-app confirmation. Browser confirm() pop-ups can be blocked (they then return "no" silently). */
function confirmBox(title, text, okLabel) {
  return new Promise((resolve) => {
    showModal(`
      <div class="modal-head"><h2 style="margin:0">${esc(title)}</h2></div>
      <div class="modal-body"><p style="margin:0">${text}</p></div>
      <div class="modal-foot"><button class="btn" id="cbNo">Cancel</button><button class="btn primary" id="cbYes">${esc(okLabel)}</button></div>`, true);
    const done = (v) => { closeModal(); resolve(v); };
    $("#cbNo").addEventListener("click", () => done(false));
    $("#cbYes").addEventListener("click", () => done(true));
    $("#cbYes").focus();
  });
}

async function submitCase() {
  if (!(await confirmBox("Submit for grading?", "Your work will be compared with the answer key. You can't change anything afterwards.", "Submit"))) return;
  setState(await sapi("POST", "/submit"));
  go("report");
}

/* ================= New case ================= */
async function createCase(body) {
  const st = await api("POST", "/api/case", body);
  Object.assign(ui, { selected: [], anchor: null, focus: 6, hits: new Set(), hitList: [], lastSearch: null, entry: null, volume: 1, hl: null });
  Object.assign(tut, { min: false, readBrief: false, openedLocker: false });
  setState(st);
  return st;
}

function openNewCase() {
  let diff = "medium", adv = false;
  const draw = () => {
    showModal(`
      <div class="modal-head"><div><h2 style="margin:0">Start a practice case</h2>
        <div class="muted small">A new crime and a new fake disk are generated for every case.</div></div>
        <span class="spacer"></span><button class="icon-btn" data-close style="font-size:18px">✕</button></div>
      <div class="modal-body">
        <h3>Difficulty</h3>
        <div class="seg" id="dSeg">${["easy", "medium", "hard"].map((x) => `<button data-d="${x}" class="${x === diff ? "active" : ""}">${x[0].toUpperCase() + x.slice(1)}</button>`).join("")}</div>
        <p class="muted small" style="margin:8px 0 16px">${{
          easy: "Deleted files are in one piece. A good way to learn the tools.",
          medium: "Some files are split into pieces or partly overwritten, so simple recovery isn't enough.",
          hard: "More pieces, a split audit log, decoy files and more noise.",
        }[diff]}</p>
        <div class="form-grid">
          <span class="muted small">Story</span>
          <select id="nScen"><option value="">Random</option><option value="exfil">Insider data leak</option><option value="fraud">Invoice fraud cover-up</option></select>
          <span class="muted small">Seed (optional)</span><input id="nSeed" class="mono" placeholder="reuse a seed to replay a case">
          <span class="muted small">Suspect</span>
          <label class="check" style="color:var(--text)"><input type="checkbox" id="nAdv" ${adv ? "checked" : ""}> Fights back: plants fake evidence and clears logs</label>
        </div>
      </div>
      <div class="modal-foot"><button class="btn" data-close>Cancel</button><button class="btn primary" id="nGo">Generate case</button></div>`, true);
    document.querySelectorAll("#dSeg button").forEach((b) => b.addEventListener("click", () => { adv = $("#nAdv").checked; diff = b.dataset.d; draw(); }));
    $("#nGo").addEventListener("click", async () => {
      const seed = parseInt($("#nSeed").value, 10);
      const st = await createCase({ difficulty: diff, scenario: $("#nScen").value || null, seed: Number.isFinite(seed) ? seed : null, adversarial: $("#nAdv").checked });
      closeModal(); go("brief");
      toast(`Case ${st.code} generated`);
    });
  };
  draw();
}

/* ================= Guided tutorial ================= */
const TUTORIAL = [
  { title: "Read the case", view: "brief", target: ".brief-hero",
    body: () => "Someone is suspected of leaking a secret project file. Read what happened, then press <b>Done</b>.",
    manual: true, done: () => tut.readBrief },
  { title: "Find a deleted file", view: "files",
    target: () => { const word = (S.title.match(/Project (\w+)/) || [])[1] || ""; const e = S.entries.find((x) => x.status === "deleted" && x.name.includes(word.slice(1))); return e ? `tr[data-id="${e.id}"]` : "tr[data-id] .name-del"; },
    body: () => "Open <b>Files</b>. Deleted files are red, and the first letter of their name is replaced by <code>?</code>. Click the red file about the secret project.",
    done: () => { const e = S.entries.find((x) => x.id === ui.entry); return !!(e && e.status === "deleted") || S.entries.some((x) => x.restored_name); } },
  { title: "Recover it", view: "files", target: "#undel",
    body: () => `Type the full name with the missing first letter restored. The project is named in the case title (<i>${esc(S.title)}</i>). Then press <b>Recover file</b>.`,
    done: () => S.entries.some((x) => x.restored_name) },
  { title: "Check what came back", view: "locker", target: "button[data-view]",
    body: () => "Recovered files go to the <b>Evidence locker</b>. Press <b>Open</b> on the file to check its content came back intact.",
    done: () => tut.openedLocker },
  { title: "Find a file with no name left", view: "disk", target: "#searchCard",
    body: () => "Some deleted files vanish from the file list completely, but their data is still on the disk. In <b>Disk blocks</b>, press the <b>Audit log</b> signature button. The red corner marks where the log starts: click that block, Shift-click the next few blocks until the text ends (watch the raw bytes), name it <code>fs_audit.log</code> and press <b>Rebuild file</b>.",
    done: () => S.locker.some((i) => i.source === "carve" && /audit/i.test(i.type)) },
  { title: "Start the timeline", view: "locker", target: "button[data-view]",
    body: () => "Open the audit log you rebuilt. Hover a line and press <span class='add-tl'>+</span> to turn it into a timeline event: choose what happened and to which file. Add at least 3 events.",
    done: () => S.timeline.length >= 3 },
  { title: "Catch a faked date", view: "files", target: ".detail",
    body: () => "One file in <b>Files</b> claims it was created months before the incident. Find it (look at the Created column) and press <b>Copy to evidence locker</b>. In the locker, press <b>DNA</b>: strand 2 compares its outside and inside dates. Decide for yourself, then set <b>Manipulation risk</b>, enter the real time and press <b>Save judgement</b>.",
    done: () => S.entries.some((e) => e.flag && e.flag.tampered) },
  { title: "Find the hidden volume", view: "disk", target: "#searchCard",
    body: () => "The striped blocks at the bottom of the map lie outside the partition. Press the <b>Hidden volume</b> signature button, click the matching block, then press <b>Open hidden volume at this block</b>.",
    done: () => S.mounted },
  { title: "Submit and see your score", view: "report", target: "#subNow",
    body: () => "You've practised every technique. Add more timeline events if you like, then submit to see your score and the real story.",
    done: () => S.submitted },
];

function renderGuide() {
  const g = $("#guide");
  if (!S || S.mode !== "tutorial" || demo.on || mentorUI.open) { g.hidden = true; return; }
  const doneFlags = TUTORIAL.map((s) => { try { return !!s.done(); } catch (e) { return false; } });
  const cur = doneFlags.indexOf(false);
  const n = doneFlags.filter(Boolean).length;
  g.hidden = false;
  g.className = "guide" + (tut.min ? " min" : "");
  const step = TUTORIAL[cur];
  g.innerHTML = `
    <div class="progress"><i style="width:${(n / TUTORIAL.length) * 100}%"></i></div>
    <div class="guide-head"><b>Guided tutorial</b><span class="muted small">${n} of ${TUTORIAL.length} done</span><span class="spacer"></span>
      <button class="icon-btn" id="gMin" title="${tut.min ? "Expand" : "Minimise"}">${tut.min ? "▴" : "▾"}</button></div>
    ${step ? `<div class="guide-cur"><div class="muted small">Step ${cur + 1}</div><h2>${step.title}</h2><p>${step.body()}</p>
      <div class="row"><button class="btn sm primary" id="gShow">Show me where</button>${step.manual ? '<button class="btn sm" id="gDone">Done</button>' : ""}
      <button class="btn sm ghost" id="gAsk">Ask the AI mentor</button></div></div>`
      : `<div class="guide-cur"><h2>Tutorial complete</h2><p>Try a practice case at medium difficulty next: files will be split into pieces.</p><button class="btn sm primary" id="gNext">Start a practice case</button></div>`}
    <ul class="guide-list">${TUTORIAL.map((s, i) => `<li class="${doneFlags[i] ? "done" : i === cur ? "now" : ""}"><span class="ck">${doneFlags[i] ? "✓" : i + 1}</span>${s.title}</li>`).join("")}</ul>`;
  $("#gMin").addEventListener("click", () => { tut.min = !tut.min; renderGuide(); });
  if ($("#gShow")) $("#gShow").addEventListener("click", () => { if (view !== step.view) go(step.view); highlight(typeof step.target === "function" ? step.target() : step.target); });
  if ($("#gDone")) $("#gDone").addEventListener("click", () => { tut.readBrief = true; ui.hl = null; renderGuide(); applyHighlight(); });
  if ($("#gAsk")) $("#gAsk").addEventListener("click", () => openMentor(`I'm on the tutorial step "${step.title}". What should I do?`));
  if ($("#gNext")) $("#gNext").addEventListener("click", () => openNewCase());
}

async function startTutorial() {
  await createCase({ mode: "tutorial" });
  go("brief");
  highlight(".brief-hero");
}

/* ================= AI mentor ================= */
const LEVEL_INFO = {
  nudge: ["Nudge", "A question to get you thinking"],
  hint: ["Hint", "Where to look and which tool to use"],
  technique: ["Explain", "How the technique works, with a made-up example"],
};
const TASK_INFO = {
  guide: ["Ask a question", "Ask anything you're stuck on."],
  correlate: ["Find connections", "Links between items and events you've collected."],
  contradictions: ["Spot contradictions", "Things in your work that don't fit together."],
  hypothesis: ["Test a hypothesis", "What would support or refute your theory."],
  corroborate: ["How to corroborate", "How an item could be independently confirmed."],
  assumptions: ["Challenge my assumptions", "Questions about the judgements you've made."],
};
const SUGGESTED = ["Where should I start?", "My recovered file turns into garbage halfway. Why?", "How do I find a deleted file that has no name left?", "How do I decide whether I can trust a piece of evidence?"];
Object.assign(mentorUI, { task: "guide", item: null });

async function loadMentorStatus() {
  try { mentorUI.status = await api("GET", "/api/mentor/status"); } catch (e) { mentorUI.status = { ai: false }; }
  renderMentor();
}

function openMentor(prefill = "") {
  mentorUI.open = true;
  renderMentor();
  renderGuide();
  if (prefill && $("#mQ")) $("#mQ").value = prefill;
  if ($("#mQ")) $("#mQ").focus();
}

function renderMentor() {
  const el = $("#mentor");
  if (!S || !mentorUI.open) { el.hidden = true; return; }
  el.hidden = false;
  const st = mentorUI.status || {};
  const hist = S.mentor || [];
  const t = mentorUI.task;
  if (t === "corroborate" && !S.locker.some((i) => i.id === mentorUI.item)) mentorUI.item = S.locker[0] ? S.locker[0].id : null;
  const input = t === "guide" ? `
      <div class="seg" id="mLvl">${Object.entries(LEVEL_INFO).map(([k, [l]]) => `<button data-l="${k}" class="${mentorUI.level === k ? "active" : ""}">${l}</button>`).join("")}</div>
      <div class="muted small" style="margin:4px 0 6px">${LEVEL_INFO[mentorUI.level][1]}</div>
      <div class="row"><textarea id="mQ" rows="2" style="flex:1;font-family:var(--sans)" placeholder="Ask about what you're stuck on…"></textarea>
        <button class="btn primary" id="mSend" ${mentorUI.busy ? "disabled" : ""}>Ask</button></div>`
    : t === "hypothesis" ? `
      <div class="row"><textarea id="mQ" rows="2" style="flex:1;font-family:var(--sans)" placeholder="e.g. The suspect copied the design file to USB, then deleted it"></textarea>
        <button class="btn primary" id="mSend" ${mentorUI.busy ? "disabled" : ""}>Test it</button></div>`
    : t === "corroborate" ? (S.locker.length ? `
      <div class="row"><select id="mItem" style="flex:1">${S.locker.map((i) => `<option value="${i.id}" ${i.id === mentorUI.item ? "selected" : ""}>${esc(i.name)}</option>`).join("")}</select>
        <button class="btn primary" id="mSend" ${mentorUI.busy ? "disabled" : ""}>Ask</button></div>`
      : '<div class="muted small">Recover something into your Evidence locker first.</div>')
    : `<button class="btn primary" id="mSend" ${mentorUI.busy ? "disabled" : ""}>${TASK_INFO[t][0]}</button>`;
  el.innerHTML = `
    <div class="mentor-head">
      <div><b>AI mentor</b><div class="muted small">${st.ai ? "Claude · helps you think, never gives answers" : `Offline mentor · built-in guidance${st.reason ? ` (${esc(st.reason)})` : ""}`}</div></div>
      <span class="spacer"></span><button class="icon-btn" id="mClose" style="font-size:18px" title="Close">✕</button></div>
    <div class="mentor-rule">It never sees the answer key and never tells you whether a piece of evidence is genuine. It shows you <b>how to check</b>, and the conclusions are yours.</div>
    <div class="mentor-msgs" id="mMsgs">
      ${hist.length ? hist.map((h) => `<div class="msg me">${esc(h.q)}</div><div class="msg bot"><div class="msg-tag">${esc((TASK_INFO[h.task] || TASK_INFO.guide)[0])}${h.task === "guide" || !h.task ? " · " + (LEVEL_INFO[h.level] || ["", ""])[0] : ""}${h.source && h.source.startsWith("claude") ? " · Claude" : " · offline"}</div>${esc(h.a).replace(/\n/g, "<br>")}</div>`).join("")
        : `<div class="muted small intro" style="padding:4px 2px 8px">Pick what you need below, or try one of these:</div>${SUGGESTED.map((q) => `<button class="sugg" data-q="${esc(q)}">${esc(q)}</button>`).join("")}`}
    </div>
    <div class="mentor-input">
      <div class="tasks">${Object.entries(TASK_INFO).map(([k, [l]]) => `<button data-t="${k}" class="${t === k ? "active" : ""}">${l}</button>`).join("")}</div>
      <div class="muted small" style="margin:6px 0">${TASK_INFO[t][1]}</div>
      ${input}
    </div>`;
  const msgs = $("#mMsgs"); msgs.scrollTop = msgs.scrollHeight;
  $("#mClose").addEventListener("click", () => { mentorUI.open = false; renderMentor(); renderGuide(); });
  el.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("click", () => { mentorUI.task = b.dataset.t; renderMentor(); }));
  el.querySelectorAll("[data-l]").forEach((b) => b.addEventListener("click", () => { const q = $("#mQ").value; mentorUI.level = b.dataset.l; renderMentor(); $("#mQ").value = q; }));
  el.querySelectorAll(".sugg").forEach((b) => b.addEventListener("click", () => { mentorUI.task = "guide"; askMentor(b.dataset.q); }));
  if ($("#mItem")) $("#mItem").addEventListener("change", (e) => { mentorUI.item = e.target.value; });
  if ($("#mSend")) $("#mSend").addEventListener("click", () => askMentor($("#mQ") ? $("#mQ").value : ""));
  if ($("#mQ")) $("#mQ").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); askMentor($("#mQ").value); } });
}

async function askMentor(q) {
  q = (q || "").trim();
  const t = mentorUI.task;
  if (mentorUI.busy || ((t === "guide" || t === "hypothesis") && !q)) return;
  const itemName = t === "corroborate" ? (S.locker.find((i) => i.id === mentorUI.item) || {}).name : "";
  const shown = q || (t === "corroborate" ? `How can I corroborate ${itemName}?` : TASK_INFO[t][0]);
  mentorUI.busy = true;
  renderMentor();
  const box = $("#mMsgs");
  box.querySelectorAll(".sugg, .intro").forEach((el) => el.remove());
  box.insertAdjacentHTML("beforeend", `<div class="msg me">${esc(shown)}</div><div class="msg bot muted">Thinking…</div>`);
  box.scrollTop = box.scrollHeight;
  try {
    await sapi("POST", "/mentor", { question: q, level: mentorUI.level, view, task: t, item_id: t === "corroborate" ? mentorUI.item : null });
    const st = await sapi("GET", "");
    mentorUI.busy = false;
    setState(st);
  } catch (e) {
    mentorUI.busy = false;
    renderMentor();
  }
}

/* ================= Demo player ================= */
const demo = { on: false, paused: false, skip: false, step: 0, total: 0 };
class DemoExit extends Error {}

async function hold(ms) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms || demo.paused) {
    if (!demo.on) throw new DemoExit();
    if (demo.skip) { demo.skip = false; return; }
    await sleep(80);
  }
}
async function typeInto(sel, text, speed = 45) {
  const el = $(sel);
  if (!el) return;
  el.value = "";
  el.focus();
  for (const ch of text) { el.value += ch; el.dispatchEvent(new Event("input")); await sleep(speed); if (!demo.on) throw new DemoExit(); }
}
async function press(sel, pause = 900) {
  highlight(sel);
  await hold(pause);
  const el = $(sel);
  if (el) el.click();
}

function caption(title, text, extra = "") {
  const c = $("#caption");
  c.hidden = false;
  c.innerHTML = `
    <div class="progress"><i style="width:${(demo.step / demo.total) * 100}%"></i></div>
    <div class="cap-body"><div class="cap-step">Demo · step ${demo.step} of ${demo.total}</div><h2>${title}</h2><p>${text}</p></div>
    <div class="cap-ctrl">${extra || `<button class="btn sm" id="dPause">${demo.paused ? "Resume" : "Pause"}</button><button class="btn sm" id="dNext">Next ›</button><span class="spacer"></span><button class="btn sm" id="dExit">Exit demo</button>`}</div>`;
  if ($("#dPause")) $("#dPause").addEventListener("click", () => { demo.paused = !demo.paused; $("#dPause").textContent = demo.paused ? "Resume" : "Pause"; });
  if ($("#dNext")) $("#dNext").addEventListener("click", () => { demo.skip = true; demo.paused = false; });
  if ($("#dExit")) $("#dExit").addEventListener("click", stopDemo);
}

function stopDemo() {
  demo.on = false;
  document.body.classList.remove("demo-running");
  $("#caption").hidden = true;
  ui.hl = null; applyHighlight();
  renderGuide();
}

async function startDemo() {
  if (demo.on) return;
  closeModal();
  mentorUI.open = false;
  Object.assign(demo, { on: true, paused: false, skip: false, step: 0 });
  document.body.classList.add("demo-running");
  try {
    await createCase({ mode: "demo" });
    const plan = await sapi("GET", "/demo-plan");
    const steps = demoSteps(plan);
    demo.total = steps.length;
    for (const s of steps) {
      demo.step++;
      caption(s.title, s.text);
      await s.run();
    }
    const r = S.report;
    demo.on = false;
    document.body.classList.remove("demo-running");
    caption("Demo complete", `The investigation scored <b>${r ? r.total : "-"}/100</b>. Every number came from comparing the work with the answer key the app generated. ${TOUCH ? "Now start a practice case and try it yourself." : "Now try it yourself: the guided tutorial takes about 5 minutes."}`,
      `<button class="btn sm primary" id="dTut">Try the guided tutorial</button><button class="btn sm" id="dStay">Explore this report</button><span class="spacer"></span><button class="btn sm" id="dClose">Close</button>`);
    $("#dTut").addEventListener("click", () => { stopDemo(); startTutorial(); });
    $("#dStay").addEventListener("click", stopDemo);
    $("#dClose").addEventListener("click", () => { stopDemo(); go("home"); });
  } catch (e) {
    if (!(e instanceof DemoExit)) { console.error(e); toast("The demo stopped unexpectedly", true); }
    stopDemo();
  }
}

function demoSteps(plan) {
  const spec = plan.undeletes.find((u) => /Design_Spec/.test(u.name)) || plan.undeletes[0];
  const others = plan.undeletes.filter((u) => u !== spec);
  const pdfCarve = plan.carves.find((c) => c.search === "%PDF");
  const auditCarve = plan.carves.find((c) => c.search === "#AUDITLOG");
  const stomp = plan.tampered[0];
  const hidden = plan.hidden_files[0];
  const lockerItem = (name) => S.locker.find((i) => i.name === name);

  return [
    { title: "An invented crime", text: "SectorZero has just generated a new case: an employee is suspected of leaking a secret project. The story, the people, the times and the devices are all made up, and a whole fake hard disk was built to match.",
      run: async () => { go("brief"); highlight(".brief-hero"); await hold(7000); } },
    { title: "The fake disk", text: "Each square is one small block of the disk. Green blocks belong to files. Dark blocks are free space, where deleted data often still sits. The striped area at the bottom is outside the normal partition, which is suspicious.",
      run: async () => { go("disk"); highlight("#grid"); await hold(8000); } },
    { title: "Deleted files show up in red", text: "In the file list, deleted files are red and have lost the first letter of their name (the file system overwrites it when deleting). This one was the secret design document.",
      run: async () => { ui.entry = spec.entry_id; go("files"); highlight(`tr[data-id="${spec.entry_id}"]`); await hold(6500); } },
    { title: "Recover it", text: "The trainee restores the missing letter and recovers the file. The app reads the file's old blocks back off the disk.",
      run: async () => {
        highlight("#rName"); await hold(800); await typeInto("#rName", spec.name, 55); await press("#undel", 700); await hold(2500);
        for (const u of others) { const r = await sapi("POST", "/undelete", { entry_id: u.entry_id, restored_name: u.name }); setState(r.state); await sleep(250); }
      } },
    { title: "Check the recovered file", text: "The recovered document opens normally: its content is back. Every item in the evidence locker also gets a SHA-256 fingerprint, as in real forensic practice.",
      run: async () => {
        go("locker"); const it = lockerItem(spec.name); highlight(`button[data-view="${it.id}"]`); await hold(1800);
        await openViewer(`/locker/${it.id}`, { item: { id: it.id } }); await hold(6000); closeModal();
      } },
    { title: "Files with no name left", text: "Some deleted files have no entry in the file list at all. The trainee searches the raw disk for the file's signature: every PDF begins with the characters <code>%PDF</code>. Red corners mark the matches.",
      run: async () => {
        go("disk"); highlight("#searchCard"); await hold(1500);
        ui.searchMode = "text"; await typeInto("#sPat", "%PDF", 90); await press("#sGo", 600); await hold(4500);
      } },
    { title: "Rebuild it from its blocks", text: "The trainee selects the blocks that belong to the file, in order, and rebuilds it. The deleted pricing sheet is back, even though the file system had forgotten it existed.",
      run: async () => {
        ui.selected = parseSpec(pdfCarve.clusters); ui.focus = ui.selected[0]; paintGrid(); loadHex();
        $("#cSpec").value = pdfCarve.clusters; highlight("#carveCard"); await hold(2500);
        await typeInto("#cName", pdfCarve.name, 45); await press("#cGo", 800); await hold(2500);
        ui.selected = parseSpec(auditCarve.clusters);
        const r = await sapi("POST", "/carve", { clusters: auditCarve.clusters, name: auditCarve.name, trim: true }); setState(r.state);
      } },
    { title: "The audit log tells the story", text: "The same trick recovered the system's audit log, which records file activity. It shows the secret file being copied to a USB drive, files being deleted, and an anti-forensics tool being run.",
      run: async () => {
        go("locker"); const it = lockerItem(auditCarve.name);
        await openViewer(`/locker/${it.id}`, { item: { id: it.id } }); await hold(9000); closeModal();
      } },
    { title: "Evidence DNA: the facts", text: "This file claims it was created months before the incident. The trainee copies it to the evidence locker and opens its <b>Evidence DNA</b>. The tool measures facts: its outside dates disagree with the date stored inside it, and the recovered audit log mentions it. The tool does not say whether it's faked.",
      run: async () => {
        ui.entry = stomp.entry_id; ui.volume = 1; go("files"); highlight(`tr[data-id="${stomp.entry_id}"]`); await hold(2500);
        await press("#exportE", 800); await hold(800);
        const it = lockerItem(stomp.name); go("locker");
        await openViewer(`/locker/${it.id}`, { item: { id: it.id }, tab: "dna" });
        highlight('.strand[data-s="2"]'); await hold(6000);
        highlight('.strand[data-s="5"]'); await hold(4500);
      } },
    { title: "Evidence DNA: the trainee's judgement", text: "Deciding is the trainee's job, and it's graded. They pick the audit log as independent corroboration, rate the manipulation risk, enter the real creation time and give their reasoning.",
      run: async () => {
        const audit = lockerItem(auditCarve.name);
        highlight('.strand[data-s="6"]'); await hold(1200);
        const cb = document.querySelector(`[data-corr="${audit.id}"]`); if (cb) { cb.click(); } await hold(1000);
        highlight('.strand[data-s="7"]'); await press('#fRisk button[data-k="high"]', 900);
        await typeInto("#fReal", stomp.true_time, 30);
        await press('#fRel button[data-k="central"]', 700);
        await typeInto("#fReason", "Outside dates disagree with core.xml; the audit log shows a date-changing tool touching this file.", 12);
        await press("#fSave", 800); await hold(2500); closeModal();
      } },
    { title: "A hidden volume", text: "The striped area outside the partition contains a volume header (<code>HVOL</code>): a hidden drive. The trainee opens it and finds a list of contacts at a competitor.",
      run: async () => {
        go("disk"); await typeInto("#sPat", "HVOL", 90); await press("#sGo", 500);
        ui.focus = plan.hvol_cluster; paintGrid(); loadHex(); $("#hAt").value = ui.focus; await hold(2500);
        await press("#mountBtn", 900); await hold(1200);
        ui.volume = 2; ui.entry = hidden.entry_id; go("files"); highlight(`tr[data-id="${hidden.entry_id}"]`); await hold(2500);
        const r = await sapi("POST", "/export", { entry_id: hidden.entry_id }); setState(r.state); await hold(2500);
      } },
    { title: "The AI mentor: a guide, not an answer machine", text: "Stuck trainees can ask the mentor to spot contradictions, find connections, test a hypothesis or challenge their assumptions. It works only from what they've found, never sees the answer key, and never says whether evidence is genuine.",
      run: async () => {
        mentorUI.task = "contradictions"; openMentor(); highlight(".tasks"); await hold(2500);
        await askMentor(""); await hold(7000);
        mentorUI.task = "guide"; mentorUI.level = "hint"; renderMentor(); await hold(600);
        await typeInto("#mQ", "Is the handover file trustworthy?", 35); await hold(400);
        await askMentor($("#mQ").value); await hold(8000);
        mentorUI.open = false; renderMentor();
      } },
    { title: "Rebuild the timeline", text: "Using the logs and recovered files, the trainee places each event in order: logon, USB plugged in, file copied, file uploaded, files deleted, dates faked, logoff.",
      run: async () => {
        go("timeline");
        for (const e of plan.events) { setState(await sapi("POST", "/timeline", e)); await sleep(380); if (!demo.on) throw new DemoExit(); }
        await hold(3500);
      } },
    { title: "Mark the evidence", text: "Only files that matter to the case are marked as evidence. Marking unrelated files would count as false alarms.",
      run: async () => {
        go("locker");
        for (const it of S.locker) { if (!it.relevant) setState(await sapi("POST", `/locker/${it.id}/relevant`, { relevant: true })); await sleep(250); }
        await hold(2500);
      } },
    { title: "Automatic grading", text: "The investigation is submitted. Because the app wrote the story, it checks every recovered byte, every date and every timeline event against its own answer key, with no instructor needed.",
      run: async () => {
        setState(await sapi("POST", "/submit")); go("report"); highlight(".score-hero"); await hold(8000);
      } },
  ];
}

/* ================= buttons ================= */
$("#demoBtn").addEventListener("click", startDemo);
$("#mentorBtn").addEventListener("click", () => (mentorUI.open ? (mentorUI.open = false, renderMentor(), renderGuide()) : openMentor()));
$("#submitBtn").addEventListener("click", submitCase);
$("#hintBtn").addEventListener("click", async () => {
  if (!(await confirmBox("Use a hint?", `A hint costs <b>${S.hint_penalty} points</b> from your final score. The AI mentor is free.`, "Show hint"))) return;
  const st = await sapi("POST", "/hint");
  setState(st);
  toast(st.hints[st.hints.length - 1]);
});

/* ================= boot ================= */
let CONFIG = { disk_image: true };
// phones and tablets have no Ctrl/Shift keys, so a tap adds or removes one block
const TOUCH = matchMedia("(hover: none)").matches;

(async function boot() {
  loadMentorStatus();
  try { CONFIG = await api("GET", "/api/config"); } catch (e) { /* keep defaults */ }
  let sid = null;
  try { sid = localStorage.getItem("sectorzero.sid"); } catch (e) { /* storage unavailable */ }
  if (sid) {
    try {
      const res = await fetch(`/api/session/${sid}`);
      if (res.ok) { S = await res.json(); if (S.mode === "demo") S = null; }
    } catch (e) { /* ignore */ }
  }
  renderChrome();
  go("home");
})();
