"use strict";

// All email content is untrusted: it is only ever inserted with textContent.
const COLUMNS = [
  { key: "brand_deal", title: "Brand Deals", cls: "deal" },
  { key: "phishing", title: "Phishing", cls: "phishing" },
  { key: "spam", title: "Spam", cls: "spam" },
];
const OTHER = { key: "other", title: "Other legitimate mail", cls: "other" };
const appEl = document.getElementById("app");
const statusEl = document.getElementById("status");
let emails = [];
let timer = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

async function getJson(url) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(`${response.status}`);
  return response.json();
}

function renderStatus(status) {
  const parts = [`${status.analyzed} of ${status.total} emails sorted`];
  if (status.analyzed < status.total) {
    parts.push(status.analyzing ? "analyzing…" : "waiting…");
  }
  parts.push(`model ${status.model}` + (status.classifier ? ` + ${status.classifier}` : ""));
  statusEl.textContent = parts.join(" · ");
}

function card(email, cls) {
  const node = el("button", `card ${cls}`);
  node.type = "button";
  const isDeal = email.category === "brand_deal";
  node.append(
    el("div", "brand", email.brand || email.from_name || "Unknown sender"),
    el("div", "offer", email.offer || email.subject || ""),
    el("div", "meta", `${email.from_address || ""} · ${email.confidence} confidence${isDeal && email.has_draft ? " · draft ready" : ""}`),
  );
  node.addEventListener("click", () => { location.hash = `#/email/${email.id}`; });
  return node;
}

function renderHome(status) {
  appEl.replaceChildren();
  const errors = [...(status.errors || []), ...(status.parse_errors || [])];
  if (errors.length) {
    const banner = el("div", "error-banner");
    banner.append(el("strong", null, "Some emails could not be processed: "), document.createTextNode(errors.join(" | ")));
    appEl.append(banner);
  }
  const grid = el("div", "columns");
  for (const column of COLUMNS) {
    const items = emails.filter((e) => e.category === column.key);
    const section = el("section", `column ${column.cls}`);
    const heading = el("h2", null, column.title);
    heading.append(el("span", "count", String(items.length)));
    section.append(heading);
    if (!items.length) section.append(el("div", "empty", status.analyzed < status.total ? "Nothing yet…" : "None"));
    items.forEach((email) => section.append(card(email, column.cls)));
    grid.append(section);
  }
  appEl.append(grid);

  const others = emails.filter((e) => e.category === OTHER.key);
  if (others.length) {
    const details = el("details", `other-section ${OTHER.cls}`);
    details.append(el("summary", null, `${OTHER.title} (${others.length})`));
    const cards = el("div", "cards");
    others.forEach((email) => cards.append(card(email, OTHER.cls)));
    details.append(cards);
    appEl.append(details);
  }
}

function block(title, cls) {
  const section = el("section", `block ${cls || ""}`);
  section.append(el("h3", null, title));
  return section;
}

function renderDetail(detail) {
  appEl.replaceChildren();
  const column = COLUMNS.find((c) => c.key === detail.category) || OTHER;
  const wrap = el("div", `detail ${column.cls}`);
  const back = el("button", "back", "← Back to inbox");
  back.addEventListener("click", () => { location.hash = ""; });
  wrap.append(back, el("span", "badge", column.title.replace(" legitimate mail", "")));
  wrap.append(el("h2", null, detail.brand || detail.from_name || "Unknown sender"));
  if (detail.offer) wrap.append(el("p", "offer", detail.offer));
  wrap.append(el("p", "muted", detail.summary));

  if (detail.reply_body) {
    const draft = block("Draft reply (for your review — never sent)");
    draft.append(el("div", "draft-subject", detail.reply_subject || ""), el("pre", "text", detail.reply_body));
    const copy = el("button", "copy", "Copy draft");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(`Subject: ${detail.reply_subject}\n\n${detail.reply_body}`);
        copy.textContent = "Copied";
      } catch { copy.textContent = "Copy failed"; }
    });
    draft.append(copy);
    wrap.append(draft);
  } else {
    const note = block(detail.category === "phishing" ? "Do not reply or click anything" : "No reply drafted", "warn");
    note.append(el("p", "text", detail.category === "brand_deal"
      ? "The model did not produce a draft for this email."
      : "Replies are only drafted for genuine brand deals."));
    wrap.append(note);
  }

  const why = block("Why it was sorted here");
  const list = el("ul", "reasons");
  detail.reasons.forEach((reason) => list.append(el("li", null, reason)));
  why.append(list, el("div", "note", `Confidence: ${detail.confidence}`));
  wrap.append(why);

  const original = block("Original email", "original");
  const message = detail.email;
  const headers = el("dl", "headers");
  const addRow = (name, value) => {
    if (value === null || value === undefined || value === "") return;
    headers.append(el("dt", null, name), el("dd", null, value));
  };
  addRow("From", [message.from_name, message.from_address && `<${message.from_address}>`].filter(Boolean).join(" "));
  addRow("Reply-To", message.reply_to);
  addRow("Subject", message.subject);
  const auth = message.authentication;
  addRow("Authentication", `SPF ${auth.spf} · DKIM ${auth.dkim} · DMARC ${auth.dmarc}`);
  original.append(headers, el("pre", "text", message.body));
  if (message.links.length) {
    const links = el("div", "note", "Links (shown as text, not clickable): " +
      message.links.map((l) => `${l.text || "link"} → ${l.url}`).join("; "));
    original.append(links);
  }
  if (message.attachments.length) {
    original.append(el("div", "note", "Attachments: " + message.attachments.map((a) => `${a.filename} (${a.type || "unknown type"})`).join(", ")));
  }
  wrap.append(original);
  appEl.append(wrap);
  window.scrollTo(0, 0);
}

async function route() {
  const match = location.hash.match(/^#\/email\/([0-9a-f]+)$/);
  if (match) {
    try {
      renderDetail(await getJson(`/api/emails/${match[1]}`));
    } catch {
      appEl.replaceChildren(el("p", "empty", "That email is not available yet."));
    }
    return;
  }
  await refresh();
}

async function refresh() {
  try {
    const data = await getJson("/api/emails");
    emails = data.emails;
    renderStatus(data.status);
    if (!location.hash.startsWith("#/email/")) renderHome(data.status);
  } catch {
    statusEl.textContent = "Cannot reach the local server.";
  }
}

window.addEventListener("hashchange", route);
route();
timer = setInterval(() => { if (!location.hash.startsWith("#/email/")) refresh(); }, 3000);
