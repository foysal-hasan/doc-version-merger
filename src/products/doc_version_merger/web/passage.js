import { action, busy, el, say } from "/static/common.js";
import { api, when } from "./shared.js";

const POLL_MS = 1500;
const TITLE = { conflict: "Conflict", combined: "Combined automatically", auto: "Changed by one side", same: "Possibly out of date" };
const RELATION = { same_meaning: "Same meaning", compatible: "Both can stand together", contradictory: "Contradictory" };

export const isPlain = (p) => p.status === "same" && !p.warnings.length;
export const plain = (p) => el("div", { className: `plain ${p.kind}`, textContent: p.base });

// A and B stand for the names of the versions, except inside quoted section titles.
const named = (merge, text) => text.replace(/'[^']*'|\b[AB]\b/g, (found) => ({ A: merge.name_a, B: merge.name_b })[found] ?? found);
const diff = (parts) => el("div", { className: "text" }, ...parts.map(([op, text]) => (op === "same" ? text : el(op === "add" ? "ins" : "del", { textContent: text }))));
const block = (title, node) => el("div", {}, el("h4", { textContent: title }), node);
const text = (value) => el("div", { className: "text", textContent: value });

// Shows one changed passage and keeps itself up to date. `changed` hears about the merge after a decision.
export function passage(merge, first, changed) {
  const node = el("section", { className: "change", tabIndex: -1 });
  const url = `/${merge.id}/passages/${first.idx}`;
  let p = first;
  function render() {
    const open = p.needs_approval && !p.choice, final = merge.status === "final", edit = el("div");
    node.className = `change ${p.status} ${open ? "open" : p.choice ? "decided" : ""}`;
    const inDocument = p.choice ? p.text : p.status === "auto" ? null : p.proposal;
    node.replaceChildren(el("h3", { textContent: `Passage ${p.idx + 1}: ${TITLE[p.status].toLowerCase()}` + (p.section ? ` in “${p.section}”` : "") }),
      p.reason && el("p", { className: "soft", textContent: named(merge, p.reason) }),
      ...p.warnings.map((w) => el("p", { className: "warn", textContent: `Check: ${named(merge, w)}` })),
      p.facts.length ? el("p", { textContent: `${named(merge, p.facts.join(". "))}.` }) : "",
      p.status === "conflict" || p.status === "combined" ? el("div", { className: "columns" }, block("Original", text(p.base ?? "(not present)")), block(merge.name_a, version(p.a, p.diff_a)), block(merge.name_b, version(p.b, p.diff_b))) : "",
      p.status === "auto" && !p.choice ? diff(p.a !== p.base ? p.diff_a : p.diff_b) : "",
      inDocument === null ? "" : block("In the merged document", text(inDocument || "(removed)")),
      p.choice ? el("p", { className: "soft", textContent: `Decided by ${p.decided_by}, ${when(p.decided_at)}` }) : "",
      final ? "" : choices(edit), edit, ...explanation(edit, final));
  }
  const version = (value, parts) => (value === null ? text("(removed)") : diff(parts));
  function choices(edit) {
    const pick = (choice, label) => {
      const b = action(label, (e) => decide(e.target, choice));
      b.setAttribute("aria-pressed", String(p.choice === choice));
      return b;
    };
    const changedText = p.status !== "same";
    return el("div", { className: "row" }, p.status !== "conflict" && pick("combined", changedText ? "Accept merged text" : "Keep as it is"),
      changedText && pick("a", p.a === null ? `Remove, as ${merge.name_a}` : `Use ${merge.name_a}`), changedText && pick("b", p.b === null ? `Remove, as ${merge.name_b}` : `Use ${merge.name_b}`),
      changedText && pick("base", p.base === null ? "Leave out" : "Keep original"), p.status === "conflict" && p.a && p.b && pick("both", "Keep both"),
      action("Write my own", () => write(edit, p.text ?? p.proposal ?? p.a ?? p.b ?? "")),
      changedText && p.explain_status !== "working" && action("Ask the AI to explain", (e) => {
        if (confirm("Send this passage to the AI provider, Anthropic?")) busy(e.target, "Asking…", async () => { p = await api(`${url}/explain`, "POST"); render(); follow(); });
      }));
  }
  function write(edit, value) {
    const input = el("textarea", { rows: 4, maxLength: 100000, value });
    input.setAttribute("aria-label", "Your text");
    edit.replaceChildren(input, action("Use this text", (e) => decide(e.target, "custom", input.value), "main"));
    input.focus();
  }
  function decide(button, choice, value) {
    busy(button, "Saving…", async () => {
      try {
        const done = await api(`${url}/decision`, "PUT", { choice, text: value, revision: p.revision });
        p = done.passage;
        render();
        node.focus({ preventScroll: true });
        changed(done.merge);
      } catch (error) {
        p = await api(url);
        if (value === undefined) render();
        changed(await api(`/${merge.id}`));
        throw error;
      }
    });
  }
  function explanation(edit, final) {
    if (p.explain_status === "working") return [el("p", { className: "soft", textContent: "The AI is reading this passage…" })];
    if (p.explain_status === "failed") return [el("p", { className: "note", textContent: `No AI explanation: ${p.explain_error}` })];
    const x = p.explanation;
    if (!x) return [];
    const names = { base: "Original", a: merge.name_a, b: merge.name_b };
    return [el("div", { className: "ai" }, el("p", {}, el("strong", { textContent: `AI: ${RELATION[x.relation]}. ` }), x.summary), ...x.evidence.map((q) => el("p", { className: "soft", textContent: `${names[q.version]}: “${q.quote}”` })),
      x.question_for_authors && el("p", { textContent: `Ask the authors: ${x.question_for_authors}` }),
      x.suggested_text && el("p", {}, "Suggested: ", el("span", { className: "text", textContent: x.suggested_text }), " ", !final && action("Edit and use", () => write(edit, x.suggested_text))),
      ...x.problems.map((textContent) => el("p", { className: "warn", textContent })))];
  }
  function follow() {
    if (p.explain_status !== "working") return;
    setTimeout(async () => {
      if (!node.isConnected) return;
      try {
        const fresh = await api(url);
        if (fresh.explain_status !== "working") { p = fresh; render(); return; }
      } catch (e) { say(e.message, true); }
      follow();
    }, POLL_MS);
  }
  render();
  follow();
  return node;
}
