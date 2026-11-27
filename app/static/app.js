// PEP Brands PO tool – single-page UI. Plain JS, no build step.
// The UI only hides buttons for convenience; every rule is enforced again by the server.
"use strict";

const $app = document.getElementById("app");
let ME = null;

// ---------- helpers ----------
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inr = (v) => (v === null || v === undefined || v === "") ? "—" :
  "₹" + Number(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const isoToDmy = (iso) => { if (!iso) return ""; const [y, m, d] = iso.split("-"); return `${d}-${m}-${y}`; };
const dateTime = (iso) => iso ? new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }).replace(/\//g, "-") : "";
const badge = (status) => `<span class="badge s-${esc(status)}">${esc(status)}</span>`;
const METHOD_LABEL = { text_layer: "Read from PDF text", ocr: "Read with OCR", manual: "Typed by hand", none: "Not readable" };
const methodBadge = (m) => `<span class="badge m-${esc(m)}">${esc(METHOD_LABEL[m] || m)}</span>`;

function toast(msg, bad = false) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.className = "toast show" + (bad ? " bad" : "");
  clearTimeout(t._h); t._h = setTimeout(() => (t.className = "toast"), 3800);
}

async function api(method, url, body, isForm = false) {
  const opts = { method, credentials: "same-origin", headers: { "X-Requested-With": "fetch" } };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  }
  let res;
  try { res = await fetch(url, opts); }
  catch { return { ok: false, status: 0, data: { error: "Can't reach the server. Check your connection and try again." } }; }
  let data = {};
  try { data = await res.json(); } catch { data = { error: `Unexpected response (${res.status}).` }; }
  if (res.status === 401 && !url.endsWith("/login")) { ME = null; renderUser(); location.hash = "#/login"; }
  return { ok: res.ok, status: res.status, data };
}

// ---------- routing ----------
window.addEventListener("hashchange", route);
async function boot() {
  const r = await api("GET", "/api/auth/me");
  ME = r.ok ? r.data.user : null;
  renderUser();
  route();
}
function route() {
  const h = location.hash || "#/";
  if (!ME && h !== "#/login") { location.hash = "#/login"; return; }
  if (h === "#/login") return viewLogin();
  if (h === "#/new") return viewNew();
  const m = h.match(/^#\/po\/(\d+)$/);
  if (m) return viewPO(Number(m[1]));
  const t = h.match(/^#\/list\/(\w+)$/);
  return viewList(t ? t[1] : null);
}
function renderUser() {
  const box = document.getElementById("userbox");
  if (!ME) { box.innerHTML = ""; return; }
  box.innerHTML = `<span><b>${esc(ME.display_name)}</b> <span class="roles">(${esc(ME.roles.join(" + ").toLowerCase())})</span></span>
    <button class="link" style="color:#fff" id="logout">Log out</button>`;
  document.getElementById("logout").onclick = async () => { await api("POST", "/api/auth/logout"); ME = null; renderUser(); location.hash = "#/login"; };
}

// ---------- login ----------
function viewLogin() {
  if (ME) { location.hash = "#/"; return; }
  $app.innerHTML = `<div class="panel login"><h1>Sign in</h1>
    <form id="lf"><label>Username</label><input name="username" autocomplete="username" required autofocus>
    <div style="height:10px"></div><label>Password</label><input name="password" type="password" autocomplete="current-password" required>
    <div id="lerr" class="field-msg" style="margin-top:10px"></div>
    <div style="height:14px"></div><button class="primary" style="width:100%">Sign in</button></form></div>`;
  document.getElementById("lf").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const r = await api("POST", "/api/auth/login", { username: f.get("username"), password: f.get("password") });
    if (!r.ok) { document.getElementById("lerr").textContent = r.data.error || "Login failed."; return; }
    ME = r.data.user; renderUser(); location.hash = "#/";
  };
}

// ---------- list ----------
async function viewList(tab) {
  const tabs = [];
  if (ME.is_approver) tabs.push(["to_decide", "Waiting for my decision"]);
  if (ME.is_creator) tabs.push(["mine", "My POs"]);
  if (ME.is_approver) tabs.push(["all", "All POs"]);
  if (!tab || !tabs.some(([k]) => k === tab)) tab = tabs[0][0];
  $app.innerHTML = `<div class="row spread" style="margin-bottom:12px"><h1 style="margin:0">Purchase orders</h1>
      ${ME.is_creator ? `<a class="btn primary" href="#/new">+ New PO</a>` : ""}</div>
    <div class="panel"><div class="tabs">${tabs.map(([k, l]) => `<a href="#/list/${k}" class="${k === tab ? "active" : ""}">${l}</a>`).join("")}</div>
    <div id="list"><p class="muted">Loading…</p></div></div>`;
  const r = await api("GET", `/api/pos?scope=${tab}`);
  const el = document.getElementById("list");
  if (!r.ok) { el.innerHTML = `<div class="banner bad">${esc(r.data.error)}</div>`; return; }
  if (!r.data.items.length) {
    el.innerHTML = `<div class="empty">${tab === "to_decide" ? "Nothing is waiting for your decision." : "No purchase orders yet."}</div>`; return;
  }
  el.innerHTML = `<table><thead><tr><th>PO number</th><th>Vendor</th><th>PO date</th><th class="num">Total</th><th>Status</th><th>Created by</th><th>Updated</th></tr></thead><tbody>
    ${r.data.items.map((p) => `<tr class="clickable" data-id="${p.id}">
      <td><b>${esc(p.po_number || "(no number yet)")}</b></td><td>${esc(p.vendor_name || "—")}</td><td>${esc(isoToDmy(p.po_date))}</td>
      <td class="num">${inr(p.document_total)}</td><td>${badge(p.status)}</td><td>${esc(p.created_by.display_name)}</td>
      <td class="small muted">${esc(dateTime(p.updated_at))}</td></tr>`).join("")}</tbody></table>`;
  el.querySelectorAll("tr.clickable").forEach((tr) => (tr.onclick = () => (location.hash = `#/po/${tr.dataset.id}`)));
}

// ---------- PO form (used for new + edit + read-only) ----------
function formHTML(po, editable) {
  const ro = editable ? "" : "readonly";
  const items = (po.line_items && po.line_items.length) ? po.line_items : (editable ? [{}] : []);
  return `<div class="grid4">
      <div><label>PO number</label><input data-field="po_number" value="${esc(po.po_number)}" ${ro}></div>
      <div><label>PO date (DD-MM-YYYY)</label><input data-field="po_date" value="${esc(isoToDmy(po.po_date) || po.po_date_raw || "")}" placeholder="15-11-2026" ${ro}></div>
      <div><label>Vendor</label><input data-field="vendor_name" value="${esc(po.vendor_name)}" ${ro}></div>
      <div><label>PO total (₹)</label><input data-field="document_total" value="${esc(po.document_total)}" inputmode="decimal" ${ro}></div>
    </div>
    <h2 style="margin-top:20px">Line items</h2>
    <div data-field="line_items"></div>
    <table class="items"><thead><tr><th class="c-sku">SKU</th><th>Description</th><th class="c-qty num">Qty</th><th class="c-price num">Unit price (₹)</th><th class="c-total num">Line total (₹)</th>${editable ? '<th class="c-x"></th>' : ""}</tr></thead>
    <tbody id="items">${items.map((li, i) => itemRow(li, i, editable)).join("")}</tbody></table>
    ${editable ? `<button type="button" class="link" id="addrow">+ Add line</button>` : ""}
    <div class="totals" id="totals"></div>`;
}
function itemRow(li, i, editable) {
  const ro = editable ? "" : "readonly";
  return `<tr>
    <td class="c-sku"><input data-field="line_items.${i}.sku" value="${esc(li.sku)}" ${ro}></td>
    <td><input data-field="line_items.${i}.description" value="${esc(li.description)}" ${ro}></td>
    <td class="c-qty"><input data-field="line_items.${i}.quantity" value="${esc(li.quantity)}" style="text-align:right" ${ro}></td>
    <td class="c-price"><input data-field="line_items.${i}.unit_price" value="${esc(li.unit_price)}" style="text-align:right" ${ro}></td>
    <td class="c-total"><input data-field="line_items.${i}.line_total" value="${esc(li.line_total)}" style="text-align:right" ${ro}></td>
    ${editable ? `<td class="c-x"><button type="button" class="link" title="Remove line" data-remove="${i}">✕</button></td>` : ""}</tr>`;
}
function readForm(root) {
  const v = (f) => { const el = root.querySelector(`[data-field="${f}"]`); return el ? el.value.trim() : ""; };
  const rows = root.querySelectorAll("#items tr");
  const line_items = [];
  rows.forEach((_, i) => line_items.push({
    sku: v(`line_items.${i}.sku`), description: v(`line_items.${i}.description`), quantity: v(`line_items.${i}.quantity`),
    unit_price: v(`line_items.${i}.unit_price`), line_total: v(`line_items.${i}.line_total`),
  }));
  return { po_number: v("po_number"), po_date: v("po_date"), vendor_name: v("vendor_name"), document_total: v("document_total"), line_items };
}
// Line-item indexes sent to the server skip fully blank rows; map them back to table rows for highlighting.
function rowIndexMap(root) {
  const map = []; let k = 0;
  root.querySelectorAll("#items tr").forEach((tr, i) => {
    const blank = [...tr.querySelectorAll("input")].every((x) => !x.value.trim());
    if (!blank) map[k++] = i;
  });
  return map;
}
function showIssues(root, checks, fieldErrors = []) {
  root.querySelectorAll(".invalid").forEach((el) => el.classList.remove("invalid"));
  root.querySelectorAll(".field-msg").forEach((el) => el.remove());
  const map = rowIndexMap(root);
  const issues = [...fieldErrors, ...((checks && checks.issues) || [])];
  for (const is of issues) {
    let f = is.field || "";
    const m = f.match(/^line_items\.(\d+)\.(\w+)$/);
    if (m) f = `line_items.${map[Number(m[1])] ?? m[1]}.${m[2]}`;
    const el = root.querySelector(`[data-field="${f}"]`);
    if (!el) continue;
    if (el.tagName === "INPUT") el.classList.add("invalid");
    if (!is.field.startsWith("line_items.")) {
      const d = document.createElement("div"); d.className = "field-msg"; d.textContent = is.message;
      if (!is.blocking) d.style.color = "var(--warn)";
      el.insertAdjacentElement("afterend", d);
    }
  }
  const box = root.querySelector("#checkbox");
  if (box) {
    const blocking = issues.filter((i) => i.blocking !== false);
    const warns = issues.filter((i) => i.blocking === false);
    box.innerHTML = (blocking.length
      ? `<div class="banner bad"><b>${blocking.length} problem${blocking.length > 1 ? "s" : ""} to fix before submitting</b><ul>${blocking.map((i) => `<li>${esc(i.message)}</li>`).join("")}</ul></div>`
      : `<div class="banner ok"><b>All checks pass.</b> Required fields present, line maths and PO total add up, PO number is new.</div>`)
      + (warns.length ? `<div class="banner warn">${warns.map((i) => esc(i.message)).join("<br>")}</div>` : "");
  }
  const tot = root.querySelector("#totals");
  if (tot && checks) {
    tot.innerHTML = `<div class="muted small">Lines add up to<br><b>${inr(checks.calculated_total)}</b></div>
      <div class="muted small">PO total says<br><b>${inr(checks.document_total)}</b></div>
      <div class="muted small">Match<br><b>${checks.totals_match === true ? "✅ yes" : checks.totals_match === false ? "❌ no" : "—"}</b></div>`;
  }
}
function wireForm(root, { poId, onChange }) {
  const tbody = root.querySelector("#items");
  let timer;
  const changed = () => { clearTimeout(timer); timer = setTimeout(async () => {
    const body = { ...readForm(root), po_id: poId || null };
    const r = await api("POST", "/api/checks", body);
    if (r.ok) showIssues(root, r.data);
    onChange && onChange();
  }, 350); };
  root.addEventListener("input", changed);
  const add = root.querySelector("#addrow");
  if (add) add.onclick = () => { tbody.insertAdjacentHTML("beforeend", itemRow({}, tbody.children.length, true)); };
  tbody.addEventListener("click", (e) => {
    const i = e.target.dataset.remove; if (i === undefined) return;
    const data = readForm(root); data.line_items.splice(Number(i), 1);
    tbody.innerHTML = data.line_items.map((li, k) => itemRow(li, k, true)).join("");
    changed();
  });
  return changed;
}

// ---------- new PO ----------
function viewNew() {
  if (!ME.is_creator) { $app.innerHTML = `<div class="banner bad">Only creators can raise POs.</div>`; return; }
  $app.innerHTML = `<h1>New purchase order</h1>
    <div class="panel"><div class="drop" id="drop"><p><b>Drop a PO PDF here</b> or</p>
      <input type="file" id="file" accept="application/pdf,.pdf" style="width:auto">
      <p class="muted small">Max 5 MB. Digital PDFs are read automatically; scans fall back to OCR or manual entry.</p></div>
      <div class="row" style="margin-top:10px"><span class="muted small">No PDF?</span><button class="link" id="manual">Type the PO in by hand</button></div></div>
    <div id="review"></div>`;
  const drop = document.getElementById("drop"), input = document.getElementById("file");
  input.onchange = () => input.files[0] && upload(input.files[0]);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]); };
  document.getElementById("manual").onclick = () => showReview({ data: {}, method: "manual" });
}
async function upload(file) {
  const review = document.getElementById("review");
  if (file.size > 5 * 1024 * 1024) { toast("That PDF is larger than 5 MB.", true); return; }
  review.innerHTML = `<div class="panel"><p class="muted">Reading ${esc(file.name)}…</p></div>`;
  const fd = new FormData(); fd.append("file", file);
  const r = await api("POST", "/api/uploads", fd, true);
  if (!r.ok) { review.innerHTML = `<div class="banner bad">${esc(r.data.error)}</div>`; return; }
  showReview({ data: r.data.extraction.data, method: r.data.extraction.extraction_method, extraction: r.data.extraction,
    uploadId: r.data.upload_id, fileUrl: r.data.file_url, filename: r.data.filename, checks: r.data.checks });
}
function showReview({ data, method, extraction, uploadId, fileUrl, filename, checks }) {
  const review = document.getElementById("review");
  let banner = "";
  if (extraction) {
    const cls = method === "text_layer" ? "ok" : method === "ocr" ? "warn" : "bad";
    banner = `<div class="banner ${cls}"><b>${esc(METHOD_LABEL[method])}.</b> ${esc(extraction.message)}
      ${extraction.warnings && extraction.warnings.length ? `<ul>${extraction.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}</div>`;
  }
  review.innerHTML = `<div class="panel" id="form">
      <div class="row spread"><h2 style="margin:0">Review and correct</h2>
        <div class="row">${methodBadge(method)} ${fileUrl ? `<a href="${fileUrl}" target="_blank" rel="noopener">Open ${esc(filename)}</a>` : ""}</div></div>
      <div style="height:12px"></div>${banner}<div id="checkbox"></div>
      ${formHTML(data, true)}
      <div class="row" style="margin-top:18px"><button class="primary" id="save">Save as draft</button>
      <span class="muted small">You can submit for approval from the PO page once all checks pass.</span></div></div>`;
  const root = document.getElementById("form");
  const recheck = wireForm(root, {});
  if (checks) showIssues(root, checks); else recheck();
  document.getElementById("save").onclick = async (e) => {
    e.target.disabled = true;
    const r = await api("POST", "/api/pos", { ...readForm(root), upload_id: uploadId || null });
    e.target.disabled = false;
    if (!r.ok) { toast(r.data.error || "Could not save.", true); showIssues(root, null, r.data.field_errors || []); return; }
    toast("Draft saved."); location.hash = `#/po/${r.data.id}`;
  };
}

// ---------- PO page ----------
async function viewPO(id) {
  $app.innerHTML = `<p class="muted">Loading…</p>`;
  const r = await api("GET", `/api/pos/${id}`);
  if (!r.ok) { $app.innerHTML = `<div class="banner bad">${esc(r.data.error)}</div><a href="#/">← Back to list</a>`; return; }
  renderPO(r.data);
}
function renderPO(po) {
  const p = po.permissions;
  const editable = p.can_edit;
  $app.innerHTML = `<p><a href="#/">← All POs</a></p>
    <div class="row spread" style="margin-bottom:12px"><h1 style="margin:0">${esc(po.po_number || "PO (no number yet)")} ${badge(po.status)}</h1>
      <div class="row">${methodBadge(po.extraction_method)} ${po.file ? `<a class="btn" href="${po.file.url}" target="_blank" rel="noopener">📄 Open original PDF</a>` : `<span class="muted small">No PDF attached</span>`}</div></div>
    ${po.status === "REJECTED" ? `<div class="banner bad"><b>Rejected by ${esc(po.decided_by?.display_name)}:</b> ${esc(po.rejection_reason)}<br><span class="small">${editable ? "Fix the PO below and submit it again." : ""}</span></div>` : ""}
    ${po.status === "APPROVED" ? `<div class="banner ok"><b>Approved</b> by ${esc(po.decided_by?.display_name)} on ${esc(dateTime(po.decided_at))}. This PO is final.</div>` : ""}
    ${po.status === "SUBMITTED" && !p.can_decide ? `<div class="banner info">Submitted and locked. Waiting for an approver${po.created_by.id === ME.id ? " (you can't approve your own PO)" : ""}.</div>` : ""}
    <div class="layout"><div>
      <div class="panel" id="form"><div id="checkbox"></div>${formHTML(po, editable)}
        ${editable ? `<div class="row" style="margin-top:18px"><button id="save">Save changes</button>
          <button class="primary" id="submit">${po.status === "REJECTED" ? "Save & resubmit" : "Save & submit for approval"}</button></div>` : ""}
      </div>
      ${p.can_decide ? `<div class="panel"><h2>Decision</h2>
        <div class="row"><button class="ok" id="approve">Approve</button></div>
        <div style="height:14px"></div><label>Reason for rejection (required to reject)</label><textarea id="reason" rows="2" placeholder="e.g. Unit price for MC-014 doesn't match the agreed rate"></textarea>
        <div style="height:8px"></div><button class="danger" id="reject">Reject</button></div>` : ""}
    </div><div>
      <div class="panel"><h2>Details</h2><dl class="kv">
        <dt>Created by</dt><dd>${esc(po.created_by.display_name)}</dd><dt>Created</dt><dd>${esc(dateTime(po.created_at))}</dd>
        ${po.submitted_at ? `<dt>Submitted</dt><dd>${esc(dateTime(po.submitted_at))}</dd>` : ""}
        ${po.decided_by ? `<dt>Decided by</dt><dd>${esc(po.decided_by.display_name)}</dd><dt>Decided</dt><dd>${esc(dateTime(po.decided_at))}</dd>` : ""}
      </dl></div>
      <div class="panel"><h2>Action history</h2><ol class="history">${po.history.map((h) => `<li><b>${esc(h.action)}</b>
        ${h.from_status && h.to_status && h.from_status !== h.to_status ? `<span class="muted small">${esc(h.from_status)} → ${esc(h.to_status)}</span>` : ""}<br>
        <span class="small">${esc(h.actor.display_name)} · ${esc(dateTime(h.at))}</span>
        ${h.remark ? `<div class="small muted">“${esc(h.remark)}”</div>` : ""}</li>`).join("")}</ol>
        <p class="muted small">History is append-only: entries can't be edited or deleted.</p></div>
    </div></div>`;
  const root = document.getElementById("form");
  showIssues(root, po.checks);
  if (editable) {
    wireForm(root, { poId: po.id });
    const save = async () => {
      const r = await api("PUT", `/api/pos/${po.id}`, readForm(root));
      if (!r.ok) { toast(r.data.error || "Could not save.", true); showIssues(root, null, r.data.field_errors || []); return null; }
      return r.data;
    };
    document.getElementById("save").onclick = async () => { const d = await save(); if (d) { toast("Saved."); renderPO(d); } };
    document.getElementById("submit").onclick = async (e) => {
      e.target.disabled = true;
      const d = await save();
      if (!d) { e.target.disabled = false; return; }
      const r = await api("POST", `/api/pos/${po.id}/submit`);
      e.target.disabled = false;
      if (!r.ok) { renderPO(d); toast(r.data.error || "Could not submit.", true); if (r.data.checks) showIssues(document.getElementById("form"), r.data.checks); return; }
      toast("Submitted for approval."); renderPO(r.data);
    };
  }
  if (p.can_decide) {
    document.getElementById("approve").onclick = async (e) => {
      if (!confirm(`Approve ${po.po_number} for ${inr(po.document_total)}?`)) return;
      e.target.disabled = true;
      const r = await api("POST", `/api/pos/${po.id}/approve`);
      if (!r.ok) { toast(r.data.error, true); return viewPO(po.id); }
      toast("Approved."); renderPO(r.data);
    };
    document.getElementById("reject").onclick = async (e) => {
      const reason = document.getElementById("reason").value.trim();
      if (!reason) { document.getElementById("reason").classList.add("invalid"); toast("Please give a reason for rejecting.", true); return; }
      e.target.disabled = true;
      const r = await api("POST", `/api/pos/${po.id}/reject`, { reason });
      if (!r.ok) { toast(r.data.error, true); return viewPO(po.id); }
      toast("Rejected."); renderPO(r.data);
    };
  }
}

boot();
