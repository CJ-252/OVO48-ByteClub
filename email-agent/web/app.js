"use strict";

// All email content is untrusted: it is only ever inserted with textContent.
const TABS = [
  { key: "brand_deal", title: "Brand Deals" },
  { key: "phishing", title: "Phishing" },
  { key: "spam", title: "Spam" },
];
const appEl = document.getElementById("app");
const statusEl = document.getElementById("status");
const tabsEl = document.getElementById("tabs");
const drawer = document.getElementById("settings");
const scrim = document.getElementById("scrim");
const toastEl = document.getElementById("toast");

let emails = [];
let status = { connected: false, total: 0, analyzed: 0, failed: 0 };
let tab = sessionStorage.getItem("tab");
let otherOpen = false;
let lastFailed = 0;
let toastTimer = null;
let connectPoll = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

async function getJson(url) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "inbox" },
    body: JSON.stringify(body || {}),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || String(response.status));
  return data;
}

function toast(message) {
  toastEl.replaceChildren(document.createTextNode(message));
  const close = el("button", null, "OK");
  close.addEventListener("click", () => { toastEl.hidden = true; });
  toastEl.append(close);
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 7000);
}

function formatDate(ms) {
  if (!ms) return "";
  return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/* ---------- tabs ---------- */
function renderTabs() {
  tabsEl.replaceChildren();
  TABS.forEach((item) => {
    const count = emails.filter((e) => e.category === item.key).length;
    const button = el("button", `tab${(tab || TABS[0].key) === item.key ? " active" : ""}`);
    button.type = "button";
    button.dataset.key = item.key;
    button.append(document.createTextNode(item.title), el("span", "count", String(count)));
    button.addEventListener("click", () => {
      tab = item.key;
      sessionStorage.setItem("tab", tab);
      location.hash = "";
      renderHome(true);
    });
    tabsEl.append(button);
  });
  tabsEl.append(el("div", "tabs-line"), el("div", "indicator"));
  moveIndicator();
}

function moveIndicator() {
  const active = tabsEl.querySelector(".tab.active");
  const indicator = tabsEl.querySelector(".indicator");
  if (!indicator) return;
  indicator.style.opacity = active ? "1" : "0";
  if (active) {
    indicator.style.width = `${active.offsetWidth}px`;
    indicator.style.transform = `translateX(${active.offsetLeft}px)`;
  }
}

/* ---------- cards ---------- */
function card(email, index) {
  const node = el("button", "card");
  node.type = "button";
  node.style.animationDelay = `${Math.min(index, 10) * 40}ms`;
  const row = el("div", "row");
  row.append(el("div", "brand", email.brand || email.from_name || "Unknown sender"), el("div", "date", formatDate(email.date_ms)));
  const meta = el("div", "meta", `${email.from_address || ""} · ${email.confidence} confidence`);
  if (email.has_draft) meta.append(document.createTextNode(" · "), el("span", "draft", "draft ready"));
  node.append(row, el("div", "offer", email.offer || email.subject || ""), meta);
  node.addEventListener("click", () => { location.hash = `#/email/${email.id}`; });
  return node;
}

function connectView() {
  const hero = el("div", "hero view");
  hero.append(el("h2", null, status.connecting ? "Finish signing in" : "Connect your Gmail"));
  if (status.connecting) {
    hero.append(el("p", null, "A Google sign-in page opened in your browser. Approve access there and this page updates by itself."));
  } else {
    hero.append(el("p", null, "Connect once and your newest emails are sorted automatically every morning at 6 AM."));
    const button = el("button", "btn", "Connect Gmail");
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await post("/api/account/connect"); startConnectPolling(); } catch (error) { toast(error.message); button.disabled = false; }
    });
    hero.append(button, el("p", "muted", "Or run this in a terminal:"), el("pre", "code", "py email-agent\\connect_gmail.py"));
  }
  return hero;
}

function renderHome(animate) {
  const view = el("div", animate ? "view" : "");
  if (!status.connected) {
    appEl.replaceChildren(connectView());
    return;
  }
  const items = emails.filter((e) => e.category === (tab || TABS[0].key));
  if (!items.length) {
    const waiting = status.analyzed < status.total;
    view.append(el("div", "empty", waiting ? "Sorting your emails…" : "Nothing here."));
  }
  items.forEach((email, index) => view.append(card(email, index)));

  const others = emails.filter((e) => e.category === "other");
  if (others.length) {
    const toggle = el("button", "other-toggle");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", String(otherOpen));
    toggle.append(el("span", null, `Other legitimate mail (${others.length})`), el("span", "chev", "▾"));
    const panel = el("div", `other-panel${otherOpen ? " open" : ""}`);
    const inner = el("div");
    others.forEach((email, index) => inner.append(card(email, index)));
    panel.append(inner);
    const setOpen = (open) => {
      otherOpen = open;
      toggle.setAttribute("aria-expanded", String(open));
      panel.classList.toggle("open", open);
    };
    toggle.addEventListener("click", () => setOpen(!otherOpen));
    panel.closeIt = () => setOpen(false);
    view.append(toggle, panel);
  }
  appEl.replaceChildren(view);
}

/* The "Other" section closes itself when you scroll past it or keep scrolling at the bottom. */
function autoClose() {
  const panel = document.querySelector(".other-panel.open");
  if (!panel) return;
  if (panel.getBoundingClientRect().bottom < 40) panel.closeIt();
}
window.addEventListener("scroll", autoClose, { passive: true });
window.addEventListener("wheel", (event) => {
  const panel = document.querySelector(".other-panel.open");
  const atBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
  if (panel && event.deltaY > 0 && atBottom && window.scrollY > 120) panel.closeIt();
}, { passive: true });

/* ---------- detail ---------- */
function block(title) {
  const section = el("section", "block");
  section.append(el("h3", null, title));
  return section;
}

function renderDetail(detail) {
  const wrap = el("div", "detail view");
  const back = el("button", "btn ghost", "← Back");
  back.type = "button";
  back.addEventListener("click", () => { location.hash = ""; });
  const title = TABS.find((t) => t.key === detail.category);
  wrap.append(back, el("span", "badge", title ? title.title : "Other"));
  wrap.append(el("h2", null, detail.brand || detail.from_name || "Unknown sender"));
  if (detail.offer) wrap.append(el("p", "offer-line", detail.offer));
  wrap.append(el("p", "muted", detail.summary));

  if (detail.reply_body) {
    const draft = block(detail.sent ? "Reply sent" : "Draft reply: edit, then send. Nothing is sent until you click Send");
    const subject = el("input", "field");
    subject.value = detail.reply_subject || "";
    const body = el("textarea", "field");
    body.value = detail.reply_body;
    subject.disabled = body.disabled = Boolean(detail.sent);
    draft.append(subject, body);
    const actions = el("div", "actions");
    const message = el("span", "note");
    if (detail.sent) {
      actions.append(el("span", "sent-note", `Sent to ${detail.sent.to} at ${detail.sent.at}`));
    } else {
      if (detail.can_send) {
        const send = el("button", "btn", `Send to ${detail.send_to}`);
        send.type = "button";
        send.addEventListener("click", async () => {
          if (!confirm(`Send this reply to ${detail.send_to}?\n\nThis sends a real email from your Gmail account.`)) return;
          send.disabled = true;
          send.classList.add("busy");
          message.className = "note";
          message.textContent = "Sending…";
          try {
            await post(`/api/emails/${detail.id}/send`, { subject: subject.value, body: body.value });
            await showDetail(detail.id);
          } catch (error) {
            send.disabled = false;
            send.classList.remove("busy");
            message.className = "note err";
            message.textContent = `Not sent: ${error.message}`;
          }
        });
        actions.append(send);
      } else {
        message.textContent = "Sending is unavailable (read-only mode or no valid reply address).";
      }
      const copy = el("button", "btn ghost", "Copy draft");
      copy.type = "button";
      copy.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(`Subject: ${subject.value}\n\n${body.value}`);
          copy.textContent = "Copied";
        } catch { copy.textContent = "Copy failed"; }
      });
      actions.append(copy);
    }
    actions.append(message);
    draft.append(actions);
    wrap.append(draft);
  } else {
    const note = block(detail.category === "phishing" ? "Do not reply or click anything" : "No reply drafted");
    note.append(el("p", "text", "Replies are only drafted for genuine brand deals."));
    wrap.append(note);
  }

  const why = block("Why it was sorted here");
  const list = el("ul", "reasons");
  detail.reasons.forEach((reason) => list.append(el("li", null, reason)));
  why.append(list, el("div", "note", `Confidence: ${detail.confidence}`));
  wrap.append(why);

  const original = block("Original email");
  const message = detail.email;
  const headers = el("dl", "headers");
  const row = (name, value) => { if (value) headers.append(el("dt", null, name), el("dd", null, value)); };
  row("From", [message.from_name, message.from_address && `<${message.from_address}>`].filter(Boolean).join(" "));
  row("Reply-To", message.reply_to);
  row("Subject", message.subject);
  const auth = message.authentication;
  row("Authentication", `SPF ${auth.spf} · DKIM ${auth.dkim} · DMARC ${auth.dmarc}`);
  original.append(headers, el("pre", "text", message.body));

  const gallery = el("div", "gallery");
  message.images.forEach((image) => {
    const img = document.createElement("img");
    img.src = `/api/emails/${detail.id}/image/${image.index}`;
    img.alt = image.filename;
    img.loading = "lazy";
    img.addEventListener("error", () => { img.remove(); toast("Can't load one of the images."); });
    gallery.append(img);
  });
  original.append(gallery);
  if (message.remote_images) {
    const load = el("button", "btn ghost", `Load ${message.remote_images} image${message.remote_images > 1 ? "s" : ""} from the web`);
    load.type = "button";
    load.addEventListener("click", () => {
      load.remove();
      for (let i = 0; i < message.remote_images; i++) {
        const img = document.createElement("img");
        img.src = `/api/emails/${detail.id}/remote/${i}`;
        img.alt = "Image from the email";
        img.addEventListener("error", () => img.remove());
        gallery.append(img);
      }
    });
    original.append(load, el("div", "note", "Web images are fetched by this app, not your browser, so the sender cannot see your address."));
  }
  if (message.links.length) {
    original.append(el("div", "note", "Links (shown as text, not clickable): " +
      message.links.map((l) => `${l.text || "link"} → ${l.url}`).join("; ")));
  }
  if (message.attachments.length) {
    original.append(el("div", "note", "Attachments: " + message.attachments.map((a) => `${a.filename} (${a.type || "unknown"})`).join(", ")));
  }
  wrap.append(original);
  appEl.replaceChildren(wrap);
  window.scrollTo(0, 0);
}

async function showDetail(id) {
  try {
    renderDetail(await getJson(`/api/emails/${id}`));
  } catch {
    toast("Can't load this email.");
    location.hash = "";
  }
}

/* ---------- settings ---------- */
async function openSettings() {
  drawer.classList.add("open");
  scrim.classList.add("show");
  drawer.setAttribute("aria-hidden", "false");
  await renderSettings();
}
function closeSettings() {
  drawer.classList.remove("open");
  scrim.classList.remove("show");
  drawer.setAttribute("aria-hidden", "true");
}

async function renderSettings() {
  let account;
  try { account = await getJson("/api/account"); } catch { toast("Can't load settings."); return; }
  const wrap = el("div");
  const close = el("button", "btn ghost", "Close");
  close.type = "button";
  close.addEventListener("click", closeSettings);
  wrap.append(close, el("h2", null, "Settings"));

  wrap.append(el("h3", null, "Account"));
  const stack = el("div", "stack");
  stack.append(el("div", null, account.connected ? (account.email || "Connected") : "Not connected"));
  if (account.connecting) stack.append(el("div", "note", "Finish signing in in the browser tab that opened…"));
  if (account.error) stack.append(el("div", "note err", account.error));
  const run = async (label, url, confirmText) => {
    if (confirmText && !confirm(confirmText)) return;
    try { await post(url); } catch (error) { toast(error.message); }
    if (url.includes("switch")) startConnectPolling();
    await refresh();
    await renderSettings();
  };
  const switchBtn = el("button", "btn ghost", "Switch account");
  switchBtn.type = "button";
  switchBtn.disabled = !account.can_connect || account.connecting;
  switchBtn.addEventListener("click", () => run("switch", "/api/account/switch", "Switch account? This signs out and removes this account's emails from this computer's cache. A Google sign-in page will open."));
  const logout = el("button", "btn danger", "Log out");
  logout.type = "button";
  logout.disabled = !account.connected;
  logout.addEventListener("click", () => run("logout", "/api/account/logout", "Log out? This forgets your Google login and clears the saved results on this computer."));
  stack.append(switchBtn, logout);
  wrap.append(stack);

  wrap.append(el("h3", null, "Your name (signs reply drafts)"));
  const names = el("div", "stack");
  const first = el("input", "field"); first.placeholder = "First name"; first.value = account.first_name;
  const last = el("input", "field"); last.placeholder = "Last name"; last.value = account.last_name;
  const save = el("button", "btn", "Save name");
  save.type = "button";
  save.addEventListener("click", async () => {
    try { await post("/api/account/profile", { first_name: first.value, last_name: last.value }); toast("Name saved."); }
    catch (error) { toast(error.message); }
  });
  names.append(first, last, save);
  wrap.append(names);

  wrap.append(el("h3", null, "Scanning"));
  const scan = el("div", "stack");
  scan.append(el("div", "note", `Last scan: ${account.last_scan || "not yet"}`), el("div", "note", `Next automatic scan: ${account.next_scan} (every day at 6:00 AM while this app is running)`));
  wrap.append(scan);

  wrap.append(el("h3", null, "Model accuracy"));
  if (account.accuracy) {
    const stat = el("div", "stat", `${Math.round(account.accuracy.accuracy * 100)}%`);
    stat.append(el("small", null, ` ${account.accuracy.correct} of ${account.accuracy.total} held-out test emails`));
    wrap.append(stat, el("div", "note", `${account.accuracy_model}, measured ${account.accuracy_date}. Real mail can differ.`));
  } else {
    wrap.append(el("div", "note", "Not measured yet. Run: py email-agent\\evaluate_classifier.py"));
  }
  drawer.replaceChildren(wrap);
}

/* ---------- status, polling, routing ---------- */
function renderStatus() {
  if (!status.connected) { statusEl.textContent = status.connecting ? "Waiting for Google sign-in…" : "Not connected"; return; }
  const parts = [`${status.analyzed} of ${status.total} emails sorted`];
  if (status.analyzed < status.total) parts.push(status.analyzing ? "analyzing…" : "waiting…");
  statusEl.textContent = parts.join(" · ");
}

async function refresh() {
  try {
    const data = await getJson("/api/emails");
    emails = data.emails;
    status = data.status;
  } catch {
    statusEl.textContent = "Cannot reach the local server.";
    return;
  }
  renderStatus();
  if (!tab) {
    // First visit: open the first category that has emails.
    const first = TABS.find((t) => emails.some((e) => e.category === t.key));
    if (first) tab = first.key;
  }
  if (status.failed > lastFailed) toast(`Can't load ${status.failed} email${status.failed > 1 ? "s" : ""}.`);
  lastFailed = status.failed;
  if (!location.hash.startsWith("#/email/")) {
    const keepOther = document.querySelector(".other-panel.open");
    renderTabs();
    renderHome(false);
    if (keepOther) window.dispatchEvent(new Event("scroll"));
  }
}

function startConnectPolling() {
  clearInterval(connectPoll);
  connectPoll = setInterval(async () => {
    await refresh();
    if (status.connected || !status.connecting) clearInterval(connectPoll);
  }, 2000);
}

async function route() {
  const match = location.hash.match(/^#\/email\/([0-9a-f]+)$/);
  if (match) {
    await showDetail(match[1]);
  } else {
    await refresh();
    renderHome(true);
  }
}

document.getElementById("settings-btn").addEventListener("click", openSettings);
scrim.addEventListener("click", closeSettings);
document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeSettings(); });
document.getElementById("scan-btn").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.classList.add("busy");
  try { await post("/api/scan"); toast("Scanning your newest emails…"); } catch (error) { toast(error.message); }
  setTimeout(() => button.classList.remove("busy"), 1500);
});
window.addEventListener("hashchange", route);
window.addEventListener("resize", moveIndicator);
route();
setInterval(() => { if (!location.hash.startsWith("#/email/")) refresh(); }, 3000);
