import { $, action, busy, el, say, showUser } from "/static/common.js";
import { isPlain, passage, plain } from "./passage.js";
import { api, when } from "./shared.js";

const PAGE = 50, POLL_MS = 1500, MAX_FILE = 1_000_000;
const VIEWS = [["pending", "What needs a decision"], ["changes", "All changes"], ["all", "Whole document"]];

function state(m) {
  if (m.status === "merging") return "Merging…";
  if (m.status === "failed") return "Not merged";
  if (m.status === "final") return "Final";
  return m.pending ? `${m.pending} to decide` : "Ready to finalize";
}
// A list that grows by pages. `load` gets the last item of the page before.
async function pages(target, load, show, label) {
  const more = el("p", {}, action(label, (e) => busy(e.target, "Loading…", next)));
  let last = null;
  async function next() {
    const items = await load(last);
    last = items.at(-1) ?? last;
    target.append(...items.map(show));
    more.hidden = items.length < PAGE;
  }
  await next();
  return [target, more];
}

// Pages
async function list() {
  const body = el("tbody"), row = (m) => el("tr", {}, el("td", {}, el("a", { href: `#m/${m.id}`, textContent: m.title })), el("td", { textContent: `${m.name_a}, ${m.name_b}` }), el("td", { textContent: `${when(m.created_at)}, ${m.created_by}` }), el("td", { textContent: state(m) }));
  const table = el("table", {}, el("thead", {}, el("tr", {}, ...["Document", "Versions", "Added", "Status"].map((textContent) => el("th", { scope: "col", textContent })))), body);
  const [, more] = await pages(body, (last) => api(`?limit=${PAGE}${last ? `&before=${last.id}` : ""}`), row, "Show older merges");
  if (body.children.length) return [el("h1", { textContent: "Merges" }), el("p", { className: "soft", textContent: "Everyone in your organization can see these merges and decide." }), el("div", { className: "scroll" }, table), more];
  return [el("h1", { textContent: "Two people edited the same document" }), el("p", { textContent: "Add the original and both edited versions. What only one person changed is merged for you, and listed so that you can check it. You decide the rest, and every decision is saved with a name." }),
    el("div", { className: "row" }, el("a", { className: "button", href: "#new", textContent: "Start a merge" }), action("Try an example", (e) => busy(e.target, "Adding…", async () => { location.hash = `#m/${(await api("/example", "POST")).id}`; })))];
}
function newMerge() {
  const version = (key, label, hint, hasName) => {
    const area = el("textarea", { name: key, rows: 14, required: key !== "base", maxLength: MAX_FILE, spellcheck: false });
    area.setAttribute("aria-label", `Text of ${label}`);
    const file = el("input", { type: "file", accept: ".md,.markdown,.txt,text/plain", onchange: () => read(file, area) });
    file.setAttribute("aria-label", `File for ${label}`);
    return el("div", {}, hasName ? el("label", {}, "Name", el("input", { name: `name_${key}`, value: label, required: true, maxLength: 80 })) : el("h3", { textContent: label }), el("small", { textContent: hint }), file, area);
  };
  const form = el("form", { className: "stack" }, el("label", {}, "Document title", el("input", { name: "title", required: true, maxLength: 200 })),
    el("div", { className: "columns" }, version("base", "Original", "The version both people started from"), version("a", "Version A", "First edited copy", true), version("b", "Version B", "Second edited copy", true)),
    el("label", { className: "check" }, el("input", { type: "checkbox", name: "explain" }), "Ask the AI to explain conflicts. This sends those passages to the AI provider, Anthropic."),
    el("div", { className: "row" }, el("button", { className: "main", textContent: "Merge" })), el("small", { textContent: "Markdown or plain text, up to 5 MB together. Save Word files and PDFs as text first. Everyone in your organization can see the merge." }));
  form.onsubmit = (e) => {
    e.preventDefault();
    const { explain, ...data } = Object.fromEntries(new FormData(form));
    if (!data.base.trim() && !confirm("Without the original, most differences become conflicts. Continue?")) return;
    busy(e.submitter, "Saving…", async () => { location.hash = `#m/${(await api("", "POST", { ...data, explain_conflicts: Boolean(explain) })).id}`; });
  };
  return [el("h1", { textContent: "New merge" }), form];
}
async function read(input, area) {
  const [file] = input.files;
  if (!file) return;
  try {
    if (file.size > MAX_FILE) throw new Error(`${file.name} is larger than 1 MB.`);
    area.value = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
    say("");
  } catch (e) {
    input.value = "";
    say(e instanceof TypeError ? `${file.name} is not UTF-8 text. Save it as plain text first.` : e.message, true);
  }
}

async function review(id) {
  let merge = await api(`/${id}`);
  const top = [el("h1", { textContent: merge.title }), el("small", { textContent: `${merge.name_a} and ${merge.name_b}. Added by ${merge.created_by}, ${when(merge.created_at)}.` })];
  const remove = el("p", {}, action("Delete merge", (e) => { if (confirm("Delete this merge, its decisions and its history for everyone?")) busy(e.target, "Deleting…", async () => { await api(`/${id}`, "DELETE"); location.hash = "#merges"; }); }));
  if (merge.status === "merging") {
    const waiting = el("p", { className: "note", textContent: "Comparing the versions…" });
    waitFor(id, waiting);
    return [...top, waiting, remove];
  }
  if (merge.status === "failed") return [...top, el("p", { className: "note", textContent: merge.error }), remove];

  const status = el("strong"), content = el("div"), bar = el("div", { className: "bar" });
  const finalize = action("Finalize", (e) => {
    if (confirm("Finalize this document? Decisions cannot change afterwards.")) busy(e.target, "Saving…", async () => { await api(`/${id}/finalize`, "POST"); await route(); return "This document is final."; });
  }, "main");
  const download = el("a", { className: "button", href: `/api/v1/doc-version-merger/merges/${id}/export`, download: "", textContent: "Download" });
  const view = el("select", { onchange: () => load().catch((e) => say(e.message, true)) }, ...VIEWS.map(([value, textContent]) => el("option", { value, textContent })));
  view.setAttribute("aria-label", "Show");
  view.value = merge.pending ? "pending" : "changes";
  function update(fresh) {
    merge = fresh;
    status.textContent = merge.status === "final" ? `Final. Approved by ${merge.finalized_by}, ${when(merge.finalized_at)}` : merge.pending ? `${merge.pending} to decide` : "Everything is decided";
    finalize.disabled = merge.pending > 0;
    bar.replaceChildren(status, view, ...(merge.status === "final" ? [] : [finalize]), ...(merge.pending ? [] : [download]));
  }
  async function load() {
    const list = el("div");
    const show = (p) => (isPlain(p) ? plain(p) : passage(merge, p, update));
    const parts = await pages(list, (last) => api(`/${id}/passages?view=${view.value}&limit=${PAGE}${last ? `&after=${last.idx}` : ""}`), show, "Show more");
    if (!list.children.length) list.append(el("p", { textContent: view.value === "pending" ? "Nothing needs a decision. Look at all changes before you finalize." : "The versions are the same." }));
    content.replaceChildren(...parts);
  }
  update(merge);
  await load();
  return [...top, merge.notice && el("p", { className: "note", textContent: merge.notice }), bar, content, history(id), remove];
}
function waitFor(id, anchor) {
  setTimeout(async () => {
    if (!anchor.isConnected) return;
    try {
      if ((await api(`/${id}`)).status !== "merging") return anchor.isConnected && route();
    } catch (e) { say(e.message, true); }
    waitFor(id, anchor);
  }, POLL_MS);
}
function history(id) {
  const box = el("details", {}, el("summary", { textContent: "History" }));
  box.ontoggle = async () => {
    if (!box.open) return;
    try {
      const entry = (h) => el("li", { textContent: `${when(h.at)}: ${h.who} ${h.action}${h.detail ? `, ${h.detail}` : ""}` });
      const parts = await pages(el("ul"), (last) => api(`/${id}/history?limit=${PAGE}${last ? `&before=${last.id}` : ""}`), entry, "Show older entries");
      box.replaceChildren(box.firstChild, ...parts);
    } catch (e) { say(e.message, true); }
  };
  return box;
}

async function route() {
  const hash = location.hash, [name, id] = hash.slice(1).split("/"), view = name === "new" ? "new" : "merges";
  document.querySelectorAll("nav a").forEach((a) => (!id && a.hash === `#${view}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("view").replaceChildren(el("p", { className: "soft", textContent: "Loading…" }));
  let parts;
  try { parts = await (name === "m" && id ? review(encodeURIComponent(id)) : view === "new" ? newMerge() : list()); }
  catch (e) { parts = [el("h1", { textContent: "This page could not be loaded" }), el("p", { textContent: e.message }), action("Try again", route)]; }
  if (location.hash !== hash) return;
  $("view").replaceChildren(...parts.filter(Boolean));
  $("view").focus({ preventScroll: true });
  scrollTo(0, 0);
}
addEventListener("hashchange", () => { say(""); route(); });
showUser().then(route).catch((e) => say(e.message, true));
