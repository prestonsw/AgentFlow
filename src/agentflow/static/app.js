// The claims canvas. The server sends the whole state of the run being watched after every event;
// this draws it. Each claim is a row that moves right: proposed, challenged, answered, ruled on.
import { GRID, MAJOR, h, s, routeWires, roundedPath } from "./canvas-core.js";

const $ = (id) => document.getElementById(id);
const token = new URLSearchParams(location.search).get("token") || "";
const FIRST_QUESTION = "Will weight loss drug pricing power erode in 2027?";

const STAGES = [["frame", "Frame"], ["research", "Research"], ["position", "Position"], ["challenge", "Challenge"],
  ["respond", "Respond"], ["review", "Review"], ["rule", "Rule"], ["answer", "Answer"]];
const GATES = {
  frame: "After the question is framed, before research starts",
  challenge: "After the challenger is done, before the teams respond",
  rule: "After the lead rules, before the answer is written",
};
const VERDICTS = { survived: "Survived", contested: "Contested", killed: "Killed" };
const ACTIONS = { defend: "Defended", revise: "Revised", concede: "Conceded" };
const JOBS = { frame: "framing", challenge: "challenges", review: "review", rule: "rulings", answer: "answer", position: "position", respond: "response" };
const SEVERITY = { fatal: "Fatal", major: "Major", minor: "Minor" };

let ws = null, runs = null, state = null, scores = null;
let view = "claims";            // or "compare"
let picked = null;              // {kind: "claim" | "team" | "answer", id}
let atHome = false;
let drafts = { gate: "", objections: {}, rulings: {} }; // what you have typed at the open gate
const pct = (n) => `${n}%`;

// ------------------------------------------------------------------ connection
function send(message) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
  else notice("Not connected to the app. Is it still running in your terminal?");
}
let noticeTimer;
function notice(text, stay = false) {
  $("notice").textContent = text;
  clearTimeout(noticeTimer);
  if (!stay) noticeTimer = setTimeout(() => ($("notice").textContent = ""), 6000);
}
function connect(tries = 0) {
  const url = new URL(`ws?token=${encodeURIComponent(token)}`, location.href);
  url.protocol = "ws:";
  ws = new WebSocket(url);
  ws.onopen = () => { tries = 0; notice("", true); if (state) send({ type: "open", run: state.id }); };
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "problem") return notice(m.text);
    if (m.type === "runs") {
      const first = !runs;
      runs = m;
      if (first && !state) { if (runs.runs.length) open(runs.runs[0].id); else atHome = true; }
    } else if (m.type === "state") {
      if (state?.id !== m.state.id) { picked = null; view = "claims"; moved = false; }
      state = m.state; scores = m.compare; atHome = false;
      const gate = state.gate ? `${state.id}/${state.gate.name}` : "";
      if (drafts.gate !== gate) notice("", true);
      if (drafts.gate !== gate) drafts = { gate, objections: {}, rulings: {} };
    }
    draw();
  };
  ws.onclose = () => { notice("Lost the connection to the app. Trying again…", true); setTimeout(() => connect(tries + 1), Math.min(5000, 400 * (tries + 1))); };
}
const open = (id) => send({ type: "open", run: id });

// ------------------------------------------------------------------ redraw only what changed
const shown = new Map();
function part(id, key, build) {
  const sig = JSON.stringify(key);
  if (shown.get(id) === sig) return false;
  shown.set(id, sig);
  const el = $(id), top = el.scrollTop;
  el.replaceChildren(...[build()].flat(3).filter(Boolean));
  el.scrollTop = top;
  return true;
}

function draw() {
  drawBar();
  const home = atHome || !state;
  $("home").hidden = !home;
  $("people").hidden = home;
  const framing = !home && state.gate?.name === "frame";
  $("frame").hidden = !framing;
  $("compare").hidden = home || framing || view !== "compare";
  $("detail").hidden = home || framing || view !== "claims" || !picked;
  if (home) { drawHome(); $("turn").hidden = true; return; }
  drawPeople();
  if (framing) part("frame", [state.id, "frame"], frameForm); else shown.delete("frame");
  drawTurn();
  if (view === "compare") part("compare", [scores, state.answer, state.baseline, state.evidence, state.status], compareView);
  drawDetail();
  drawCanvas();
}

// ------------------------------------------------------------------ top bar
function drawBar() {
  const now = STAGES.findIndex(([k]) => k === state?.stage);
  const over = state && state.status !== "running";
  part("bar", [runs, state?.id, state?.stage, state?.status, view, atHome], () => {
    const mark = (r) => (r.waiting ? "Your turn: " : r.status === "running" ? "Running: " : r.status === "failed" || r.status === "stopped" ? "Stopped: " : "");
    const list = runs?.runs || [];
    const inRun = state && !atHome;
    return [
      list.length ? h("select", { "aria-label": "Run", onchange: (e) => { atHome = false; open(e.target.value); } },
        atHome ? h("option", { value: "", selected: true, disabled: true, text: "Pick a run" }) : null,
        list.map((r) => h("option", { value: r.id, selected: inRun && r.id === state.id, text: mark(r) + (r.scripted ? "Example: " : "") + r.question }))) : h("b", { text: "agentflow" }),
      h("button", { onclick: () => { atHome = true; draw(); }, text: "New question" }),
      h("div", { class: "grow" }, inRun ? h("ol", { class: "steps" }, STAGES.map(([k, label], i) =>
        h("li", { class: state.status === "done" || i < now ? "past" : i === now && !over ? "now" : "", "aria-current": i === now && !over ? "step" : null, text: label }))) : null),
      inRun ? [
        state.status === "running" ? h("button", { onclick: () => send({ type: "stop", run: state.id }), text: "Stop" }) : null,
        h("span", { class: "pair", role: "group", "aria-label": "View" },
          h("button", { "aria-pressed": String(view === "claims"), onclick: () => { view = "claims"; draw(); }, text: "Claims" }),
          h("button", { "aria-pressed": String(view === "compare"), onclick: () => { view = "compare"; draw(); }, text: "Compare" })),
        view === "claims" ? h("span", { class: "pair", role: "group", "aria-label": "Zoom" },
          h("button", { "aria-label": "Zoom out", onclick: () => zoomAt(1 / 1.25), text: "−" }),
          h("button", { "aria-label": "Zoom in", onclick: () => zoomAt(1.25), text: "+" }),
          h("button", { onclick: () => fit(true), text: "Fit" })) : null] : null,
    ];
  });
}

// ------------------------------------------------------------------ a new question
function drawHome() {
  part("home", [runs?.backend, runs?.model], () => {
    if (!runs) return [];
    const question = h("textarea", { id: "q", rows: 2 });
    question.value = FIRST_QUESTION;
    const boxes = runs.gates.map((g) => h("label", {}, h("input", { type: "checkbox", value: g, checked: true }), GATES[g]));
    const start = (example) => send({ type: "start", example, question: question.value,
      gates: boxes.map((b) => b.firstChild).filter((b) => b.checked).map((b) => b.value) });
    const through = { api: `the Claude API (${runs.model})`, "claude-code": `Claude Code on this computer (${runs.model})` }[runs.backend];
    return h("div", { class: "sheet" },
      h("h1", { text: "What do you want to find out?" }),
      h("div", { class: "field" }, h("label", { for: "q", text: "Question" }), question,
        h("p", { class: "muted", text: "Works best for a question that will turn out yes or no by some date." })),
      h("fieldset", {}, h("legend", { text: "Stop and wait for you" }), boxes),
      runs.backend ? h("p", { class: "muted", text: `Two teams, a challenger and a lead will research it, and a single agent will answer it separately. They use ${through}, and what they use counts against that account.` })
        : h("p", { class: "callout" }, "Claude is not connected yet. Sign in to Claude Code on this computer, or set ", h("code", { text: "ANTHROPIC_API_KEY" }), ", then start the app again. The example works without either."),
      h("div", { class: "row" },
        h("button", { class: "primary", disabled: !runs.backend, onclick: () => start(false), text: "Start research" }),
        h("button", { onclick: () => start(true), text: "Play the example" }),
        h("span", { class: "muted", text: "A made-up question with scripted agents. Free, about a minute." })));
  });
}

// ------------------------------------------------------------------ agents and activity
function drawPeople() {
  part("people", [state.agents, state.log, state.teams, state.scripted], () => {
    const groups = [["", "Whole organization"], ...Object.values(state.teams).map((t) => [t.id, t.name])];
    const agents = Object.entries(state.agents);
    const row = ([key, a]) => h("li", { class: "agent" }, h("span", { class: `dot ${a.status}` }), h("span", {}, a.name, JOBS[key.split("-")[0]] ? h("span", { class: "muted", text: `, ${JOBS[key.split("-")[0]]}` }) : null),
      h("span", { class: "muted num", text: a.status === "done" ? (a.tokens ? `${Math.round(a.tokens / 1000)}k` : "") : a.status, title: a.tokens ? "Tokens read and written" : null }));
    return [
      state.scripted ? h("p", { class: "callout", text: "Scripted example. No AI is running and the documents are made up." }) : null,
      groups.map(([id, name]) => {
        const mine = agents.filter(([k, a]) => a.team === id && k !== "baseline");
        return mine.length ? [h("h2", { text: name }), h("ul", {}, mine.map(row))] : null;
      }),
      state.agents.baseline ? [h("h2", { text: "For comparison" }), h("ul", {}, row(["", state.agents.baseline]))] : null,
      state.log.length ? [h("h2", { text: "Activity" }), h("ul", { class: "log" },
        state.log.slice(-40).reverse().map((l) => h("li", {}, h("b", { text: l.actor }), " ", l.text)))] : null];
  });
}

// ------------------------------------------------------------------ your turn
function frameForm() {
  const f = state.frame, teams = Object.values(state.teams);
  const field = (label, value, rows = 2) => {
    const id = `f${Math.random().toString(36).slice(2)}`, box = h("textarea", { id, rows });
    box.value = value;
    return { box, el: h("div", { class: "field" }, h("label", { for: id, text: label }), box) };
  };
  const proposition = field("The statement to test", f.proposition);
  const yes = field("Counts as yes", f.yes_means, 4), no = field("Counts as no", f.no_means, 4);
  const labels = f.explanations.map((e, i) => field(`${teams[i].name} starts from`, e.label, 1));
  const texts = f.explanations.map((e) => field("In full", e.explanation, 4));
  return h("div", { class: "sheet" },
    h("div", {}, h("h1", { text: "Your turn: is this the right question?" }),
      h("p", { class: "muted", text: `You asked: ${state.question} Everyone, including the single agent, will work on the statement below.` })),
    proposition.el, h("div", { class: "two" }, yes.el, no.el),
    h("div", { class: "two" }, labels.map((l, i) => h("div", { class: "field" }, l.el, texts[i].el))),
    h("div", { class: "row" }, h("button", { class: "primary", text: "Start research", onclick: () => decide({
      proposition: proposition.box.value, yes_means: yes.box.value, no_means: no.box.value,
      explanations: labels.map((l, i) => ({ label: l.box.value, explanation: texts[i].box.value })) }) })));
}
const decide = (decision) => send({ type: "decide", run: state.id, gate: state.gate.name, decision });

function drawTurn() {
  const el = $("turn"), gate = state.gate?.name;
  const ended = state.status === "failed" || state.status === "stopped";
  el.hidden = !(ended || gate === "challenge" || gate === "rule");
  el.classList.toggle("ended", ended);
  if (el.hidden) return shown.delete("turn");
  const objections = Object.entries(drafts.objections).filter(([, t]) => t.trim());
  const rulings = Object.entries(drafts.rulings).filter(([, r]) => r.verdict);
  const n = gate === "challenge" ? objections.length : rulings.length;
  part("turn", [state.id, gate, n, ended && state.error], () => {
    if (ended) return [h("span", { text: `${state.error.replace(/\.?$/, ".")} Finished work is saved.` }), h("button", { class: "primary", onclick: () => send({ type: "resume", run: state.id }), text: "Resume" })];
    const [ask, one, many] = gate === "challenge"
      ? ["Your turn. Pick a claim to object to it, or let the teams respond.", "objection", "objections"]
      : ["Your turn. Pick a claim to change its ruling, or let the lead write the answer.", "change", "changes"];
    return [h("span", { text: ask }), h("button", { class: "primary", text: n ? `Continue with ${n} ${n === 1 ? one : many}` : "Continue",
      onclick: () => decide(gate === "challenge"
        ? { challenges: Object.entries(drafts.objections).filter(([, t]) => t.trim()).map(([claim_id, text]) => ({ claim_id, text })) }
        : { overrides: Object.entries(drafts.rulings).filter(([, r]) => r.verdict).map(([claim_id, r]) => ({ claim_id, ...r })) }) })];
  });
}

// What you can do to the claim that is open in the side panel.
function yourMove(claim) {
  const gate = state.gate?.name;
  if (gate === "challenge") {
    const box = h("textarea", { id: "mine", rows: 4, placeholder: "What is wrong with this claim?", oninput: (e) => { drafts.objections[claim.id] = e.target.value; drawTurn(); } });
    box.value = drafts.objections[claim.id] || "";
    return h("div", { class: "yours" }, h("label", { for: "mine", text: "Your objection" }), box,
      h("p", { text: "The team has to answer it, and the challenger decides whether the answer is good enough." }));
  }
  if (gate === "rule") {
    const mine = (drafts.rulings[claim.id] ||= { verdict: "", reason: "" });
    const reason = h("textarea", { id: "why", rows: 3, oninput: (e) => { mine.reason = e.target.value; } });
    reason.value = mine.reason;
    const pick = h("select", { id: "mine", onchange: (e) => { mine.verdict = e.target.value; drawTurn(); } },
      h("option", { value: "", text: "Keep the lead's ruling" }),
      Object.entries(VERDICTS).filter(([k]) => k !== claim.verdict).map(([k, t]) => h("option", { value: k, selected: mine.verdict === k, text: t })));
    return h("div", { class: "yours" }, h("label", { for: "mine", text: "Change the ruling" }), pick, h("label", { for: "why", text: "Reason" }), reason);
  }
  return null;
}

// ------------------------------------------------------------------ details
function sourceStatus(e) {
  if (e.status === "checking") return ["", "…", "Looking for the quote on the page"];
  if (e.status === "not_found") return ["bad", "✗", "The quote is not on the page"];
  if (e.verdict === "misleading") return ["bad", "✗", "The quote is real but misleading here"];
  if (e.verdict === "does_not_support") return ["bad", "✗", "The source does not support the claim"];
  if (e.status === "found") return ["good", "✓", "The quote is on the page"];
  if (e.verdict === "supports") return ["good", "✓", e.status === "partial" ? "Most of the quote is on the page, and the challenger says it supports the claim" : "The app could not open the page, but the challenger did and says it supports the claim"];
  if (e.status === "partial") return ["open", "?", "Only most of the quote is on the page"];
  return ["open", "?", `The page could not be checked: ${e.note}`];
}
function sourceEl(id) {
  const e = state.evidence[id], [tone, mark, text] = sourceStatus(e);
  const safe = /^https?:\/\//i.test(e.url);
  return h("div", { class: "source" },
    safe ? h("a", { href: e.url, target: "_blank", rel: "noopener noreferrer", text: e.title || e.url }) : h("b", { text: e.title || e.url }),
    h("div", { class: "muted", text: [e.publisher, e.published, e.source_type].filter(Boolean).join(", ") }),
    h("blockquote", { text: e.quote }),
    h("div", { class: tone, text: `${mark} ${text}` }),
    e.verdict_note ? h("div", { class: "muted", text: `Challenger: ${e.verdict_note}` }) : null);
}
const closeButton = () => h("button", { "aria-label": "Close details", onclick: () => { picked = null; draw(); }, text: "×" });

function claimDetail(c) {
  const team = state.teams[c.team];
  return [
    h("div", { class: "top" }, h("h2", {}, h("span", { class: "id", text: `${c.id} ` }), c.text), closeButton()),
    h("p", { class: "muted", text: `${team.name}, ${pct(c.confidence)} confident${c.confidence !== c.first_confidence ? ` (started at ${pct(c.first_confidence)})` : ""}` }),
    yourMove(c),
    h("h3", { text: "What happened to it" }),
    h("ol", { class: "history" }, c.history.map((x) => h("li", {},
      h("div", {}, h("b", { text: x.actor }), ` ${x.action}`, x.severity ? ` (${SEVERITY[x.severity].toLowerCase()})` : "", x.confidence !== undefined ? ` at ${pct(x.confidence)}` : ""),
      h("div", { text: x.text }),
      x.before && (x.before.text !== x.after.text || x.before.confidence !== x.after.confidence) ? h("div", { class: "was" },
        x.before.text !== x.after.text ? h("div", { text: `Now reads: ${x.after.text}` }) : null,
        x.before.confidence !== x.after.confidence ? h("div", { class: "num", text: `Confidence ${pct(x.before.confidence)} → ${pct(x.after.confidence)}` }) : null) : null,
      x.rule_note ? h("div", { class: "was", text: `Rule applied by the app: ${x.rule_note}` }) : null))),
    h("h3", { text: "Evidence it rests on" }),
    c.evidence.length ? c.evidence.map(sourceEl) : h("p", { class: "muted", text: "None." }),
    (() => {
      const first = c.history.find((x) => x.before)?.before.evidence || [];
      const gone = first.filter((e) => !c.evidence.includes(e));
      return gone.length ? [h("h3", { text: "Evidence the team stopped using" }), gone.map(sourceEl)] : null;
    })(),
    (() => {
      const against = Object.values(state.challenges).filter((d) => d.claim_id === c.id).flatMap((d) => d.evidence).filter((e) => !c.evidence.includes(e));
      return against.length ? [h("h3", { text: "Evidence against it" }), against.map(sourceEl)] : null;
    })(),
    h("h3", { text: "Why it matters" }), h("p", { text: c.matters_because }),
    h("h3", { text: "What would prove it wrong" }), h("p", { text: c.falsifier })];
}

function teamDetail(t) {
  const mine = Object.values(state.findings).filter((f) => f.team === t.id);
  const why = new Map(t.dropped.map((d) => [d.finding_id, d.reason]));
  const finding = (f) => h("div", { class: "source" }, h("div", { text: f.text }),
    h("div", { class: "muted", text: `${f.by}, ${pct(f.confidence)} confident` }),
    why.has(f.id) ? h("div", { class: "bad", text: `Dropped: ${why.get(f.id)}` }) : null,
    f.evidence.map(sourceEl));
  const kept = mine.filter((f) => !why.has(f.id)), dropped = mine.filter((f) => why.has(f.id));
  return [h("div", { class: "top" }, h("h2", { text: `${t.name}: ${t.label}` }), closeButton()),
    h("h3", { text: "Started from" }), h("p", { text: t.explanation }),
    t.position ? [h("h3", { text: `Ended up saying (${pct(t.position.confidence)} confident)` }), h("p", { text: t.position.headline }),
      h("h3", { text: "Best case against it, in the team's words" }), h("p", { text: t.position.strongest_rival })] : null,
    dropped.length ? [h("h3", { text: "Findings that did not leave the team" }), dropped.map(finding)] : null,
    kept.length ? [h("h3", { text: t.position ? "Findings behind its claims" : "Findings so far" }), kept.map(finding)] : null];
}

function answerDetail() {
  const a = state.answer, f = state.frame;
  return [h("div", { class: "top" }, h("h2", { text: a ? a.answer : f.proposition }), closeButton()),
    a ? [h("h3", { text: "The statement" }), h("p", { text: f.proposition })] : null,
    h("h3", { text: "Counts as yes" }), h("p", { text: f.yes_means }),
    h("h3", { text: "Counts as no" }), h("p", { text: f.no_means }),
    f.definitions.length ? [h("h3", { text: "Definitions" }), h("ul", {}, f.definitions.map((d) => h("li", { text: d })))] : null,
    a ? [h("h3", { text: "Reasoning" }), h("p", { text: a.reasoning }),
      h("h3", { text: "The lead on the dissent" }), h("p", { text: a.dissent }),
      h("h3", { text: "What would change this answer" }), h("ul", {}, a.would_change.map((w) => h("li", { text: w })))] : null];
}

function drawDetail() {
  if ($("detail").hidden) return shown.delete("detail");
  const c = picked.kind === "claim" ? state.claims[picked.id] : null, t = picked.kind === "team" ? state.teams[picked.id] : null;
  if (picked.kind === "claim" && !c) { picked = null; $("detail").hidden = true; return; }
  const ids = c ? [...c.evidence, ...c.history.flatMap((x) => [...(x.evidence || []), ...(x.before?.evidence || [])])]
    : t ? Object.values(state.findings).filter((f) => f.team === t.id).flatMap((f) => f.evidence) : [];
  const key = `${picked.kind}/${picked.id}`;
  const fresh = $("detail").dataset.key !== key;
  $("detail").dataset.key = key;
  part("detail", [state.id, picked, c, t, ids.map((i) => state.evidence[i]), state.gate, c || t ? 0 : [state.frame, state.answer]],
    () => (c ? claimDetail(c) : t ? teamDetail(t) : answerDetail()));
  if (fresh) $("detail").scrollTop = 0;
}

// ------------------------------------------------------------------ comparison
function compareView() {
  const { org, single } = scores, a = state.answer, b = state.baseline;
  const side = (title, x, extra) => h("div", { class: "side" }, h("h2", { text: title }),
    x ? [h("div", { class: "big num", text: pct(x.probability) }), range(x), h("p", { text: x.answer }), h("h3", { text: "Reasoning" }), h("p", { text: x.reasoning }), ...extra]
      : h("p", { class: "muted", text: state.status === "running" ? "No answer yet." : "It did not get to an answer." }));
  const time = (n) => (n < 90 ? `${Math.round(n)} s` : `${Math.round(n / 60)} min`);
  const rows = [
    ["Claims made", org.claims, single.claims],
    ["Claims revised or given up after a challenge", org.changed, "Not challenged"],
    ["Claims killed", org.killed, "Not reviewed"],
    ["Claims left contested", org.contested, "Not reviewed"],
    ["Objections still standing, shown with the answer", org.dissent, "Not recorded"],
    ["Quotes collected", org.quotes, single.quotes],
    ["Quotes found on their page", org.found, single.found],
    ["Quotes missing from their page", org.not_found, single.not_found],
    ["Quotes that could not be fully checked", org.unreachable, single.unreachable],
    ["Different websites", org.sites, single.sites],
    ["Agent jobs", org.calls, single.calls],
    ...(state.scripted ? [] : [["Agent working time", time(org.seconds), time(single.seconds)],
      ["Tokens read and written", org.tokens.toLocaleString(), single.tokens.toLocaleString()],
      ...(org.cost !== null && single.cost !== null ? [["Cost reported by Claude Code", `$${org.cost.toFixed(2)}`, `$${single.cost.toFixed(2)}`]] : [])])];
  return h("div", { class: "sheet" },
    h("div", {}, h("h1", { text: state.frame?.proposition || state.question }),
      h("p", { class: "muted", text: state.scripted ? "This example is scripted, so it shows how the comparison works and says nothing about which approach is better."
        : "Both worked on the same statement with the same model and tools. The organization also did more work, so a better answer is not proof that its structure is why. The real test is what happens." })),
    h("div", { class: "two" },
      side("Organization", a, a ? [h("h3", { text: "Dissent" }), h("p", { text: a.dissent })] : []),
      side("Single agent", b, b ? [h("h3", { text: "Its claims" }), ...b.claims.map((c) => h("details", {}, h("summary", { text: `${c.text} (${pct(c.confidence)})` }), c.evidence.map(sourceEl)))] : [])),
    h("table", {}, h("thead", {}, h("tr", {}, h("th", { text: "" }), h("th", { text: "Organization" }), h("th", { text: "Single agent" }))),
      h("tbody", {}, rows.map(([t, x, y]) => h("tr", {}, h("th", { scope: "row", text: t }), h("td", { class: "num", text: x }), h("td", { class: "num", text: y }))))));
}
function range(x) {
  const el = h("div", { class: "range", role: "img", "aria-label": `${pct(x.probability)}, plausible range ${pct(x.low)} to ${pct(x.high)}`, title: `Plausible range ${pct(x.low)} to ${pct(x.high)}` }, h("i"), h("b"));
  el.children[0].style.left = pct(x.low); el.children[0].style.right = pct(100 - x.high);
  el.children[1].style.left = pct(x.probability);
  return el;
}

// ------------------------------------------------------------------ canvas: cards
const COL = { claim: [0, 330], challenge: [390, 330], response: [780, 310], ruling: [1150, 280], answer: [1530, 350] };
const BAND = COL.ruling[0] + COL.ruling[1] + 40;
const PORT = 26; // height of a card's main wire from its top, level across a row
let wireList = [], cardRects = [], bounds = { w: COL.answer[0] + COL.answer[1], h: 800 };

function card(col, y, cls, onpick, ...content) {
  const el = h("div", { class: `card ${cls}`, role: onpick ? "button" : null, tabindex: onpick ? 0 : null }, ...content);
  el.style.left = `${COL[col][0]}px`; el.style.width = `${COL[col][1]}px`; el.style.top = `${y}px`;
  if (onpick) {
    el.dataset.pick = "1";
    el.pick = onpick;
    el.addEventListener("keydown", (e) => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onpick(); } });
  }
  $("world").append(el);
  cardRects.push({ x: COL[col][0], y, w: COL[col][1], h: el.offsetHeight });
  return el;
}
const sources = (ids) => h("div", { class: "sources" }, ids.map((id) => {
  const e = state.evidence[id], [tone, mark, text] = sourceStatus(e);
  return h("span", { title: `${text}\n${e.title}` }, h("span", { class: tone, text: `${mark} ` }), e.site);
}));
const pick = (kind, id) => () => { picked = { kind, id }; draw(); $("canvas").focus({ preventScroll: true }); };

function drawCanvas() {
  const { log, agents, baseline, status, ...rest } = state;
  const sig = JSON.stringify([rest, picked]);
  if (shown.get("canvas") === sig) return;
  shown.set("canvas", sig);
  const focused = document.activeElement?.dataset?.key;
  $("world").replaceChildren();
  wireList = []; cardRects = [];
  const claims = Object.values(state.claims), challenges = Object.values(state.challenges);
  const heads = { claim: "Claim as proposed", challenge: "Challenge", response: "Team's response", ruling: "Ruling", answer: "Answer" };
  for (const [k, label] of Object.entries(heads)) {
    const el = h("div", { class: "col-head", text: label });
    el.style.left = `${COL[k][0]}px`; el.style.top = "-44px";
    $("world").append(el);
  }
  let y = 0;
  for (const t of Object.values(state.teams)) {
    const top = y, band = h("div", { class: "band" });
    const dropped = t.dropped.length;
    const head = h("div", { class: "band-head" },
      h("p", {}, h("h2", { text: t.label ? `${t.name}: ${t.label}` : t.name }), "  ", t.label ? h("button", { class: "link", onclick: pick("team", t.id), text: dropped ? `${dropped} ${dropped === 1 ? "finding" : "findings"} dropped inside the team` : "About this team" }) : null),
      h("p", { class: "muted", text: t.position ? t.position.headline : t.explanation }));
    head.style.left = "-20px"; head.style.top = `${y}px`; head.style.width = `${BAND}px`;
    $("world").append(band, head);
    y += head.offsetHeight + 20;
    const mine = claims.filter((c) => c.team === t.id);
    if (!mine.length) {
      const found = Object.values(state.findings).filter((f) => f.team === t.id);
      if (!found.length) y += card("claim", y, "waiting", null, state.frame ? "Research has not turned anything up yet." : "Waiting for the question to be framed.").offsetHeight + 24;
      for (const f of found) {
        const el = card("claim", y, "waiting", pick("team", t.id), h("header", {}, h("span", { class: "tag", text: "Finding" }), h("span", { class: "end num", text: pct(f.confidence) })),
          h("div", { class: "clamp", text: f.text }), sources(f.evidence));
        y += el.offsetHeight + 20;
      }
    }
    for (const c of mine) y = claimRow(c, challenges.filter((d) => d.claim_id === c.id), y) + 28;
    band.style.left = "-20px"; band.style.top = `${top}px`; band.style.width = `${BAND}px`; band.style.height = `${y - top}px`;
    y += 32;
  }
  const answerBottom = answerCards(claims, challenges);
  bounds = { w: COL.answer[0] + COL.answer[1], h: Math.max(y - 32, answerBottom) };
  if (focused) $("world").querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  if (!moved && !picked) fit(false);
  drawWires();
}

function claimRow(c, ds, y) {
  const on = picked?.kind === "claim" && picked.id === c.id ? " picked" : "";
  const go = pick("claim", c.id), wire = c.verdict || "plain";
  const made = [];
  const add = (col, cls, ...content) => { const el = card(col, y, cls + on, go, ...content); el.dataset.key = `${c.id}/${col}`; made.push(el); return el; };
  const original = c.history.find((x) => x.before)?.before.evidence || c.evidence;
  add("claim", c.verdict === "killed" ? "faded" : "", h("header", {}, h("span", { class: "id", text: c.id }), h("span", { class: "end num", text: pct(c.first_confidence) })),
    h("div", { class: "clamp", text: c.original }), sources(original));
  let from = "claim";
  const link = (to, cls = wire, extra = {}) => wireList.push({ id: `${c.id}-${from}-${to}`, key: `${c.id}-${from}`, cls, a: { x: COL[from][0] + COL[from][1], y: y + PORT }, b: { x: COL[to][0], y: y + PORT }, ...extra });
  if (ds.length) {
    add("challenge", "", ds.map((d) => h("div", { class: "objection" }, h("header", {},
      h("span", { class: `tag ${d.severity === "minor" ? "open" : "bad"}`, text: `${SEVERITY[d.severity]} objection` }),
      h("span", { class: "end muted", text: d.outcome === "stands" ? "Still stands" : d.outcome === "resolved" ? "Resolved" : d.by })),
      h("div", { class: "clamp", text: d.text }))));
    link("challenge"); from = "challenge";
  }
  if (c.action) {
    const revised = c.text !== c.original, changed = c.history.find((x) => x.after)?.after.confidence;
    add("response", "", h("header", {}, h("span", { class: `tag ${c.action === "concede" ? "bad" : c.action === "revise" ? "open" : "good"}`, text: ACTIONS[c.action] }),
      h("span", { class: "end num", text: changed !== c.first_confidence ? `${pct(c.first_confidence)} → ${pct(changed)}` : pct(changed) })),
      h("div", { class: "clamp", text: revised ? c.text : c.reply }), revised ? sources(c.evidence) : null);
    link("response"); from = "response";
  }
  const stands = ds.filter((d) => d.outcome === "stands").length;
  if (c.verdict) {
    const el = add("ruling", c.verdict, h("header", {}, h("span", { class: "tag", text: VERDICTS[c.verdict] }), c.ruled_by === "You" ? h("span", { class: "muted", text: "by you" }) : null, h("span", { class: "end num", text: pct(c.confidence) })),
      h("div", { class: "clamp", text: c.rule_note || c.reason }),
      stands ? h("div", { class: "bad", text: c.verdict === "killed" ? `${stands} ${stands === 1 ? "objection" : "objections"} stood` : stands === 1 ? "1 objection goes with it" : `${stands} objections go with it` }) : null);
    link("ruling");
    if (stands) {
      const ch = made[1], low = Math.max(PORT + 24, Math.min(ch.offsetHeight, 400) - 20);
      wireList.push({ id: `${c.id}-dissent`, key: `${c.id}-dissent`, cls: "dissent", a: { x: COL.challenge[0] + COL.challenge[1], y: y + low }, b: { x: COL.ruling[0], y: y + Math.max(PORT + 24, el.offsetHeight - 24) } });
    }
    c.rulingBox = { y, h: el.offsetHeight };
  }
  return y + Math.max(...made.map((e) => e.offsetHeight));
}

function answerCards(claims, challenges) {
  const f = state.frame, a = state.answer;
  if (!f) return 0;
  const on = picked?.kind === "answer" ? " picked" : "";
  const el = card("answer", 0, (a ? "" : "waiting") + on, pick("answer", ""),
    h("header", {}, h("b", { text: f.proposition })),
    a ? [h("div", { class: "big num", text: pct(a.probability) }), h("div", { class: "muted", text: `chance it turns out true, plausibly ${pct(a.low)} to ${pct(a.high)}` }), range(a), h("div", { text: a.answer })]
      : h("div", { text: "No answer yet." }));
  let bottom = el.offsetHeight;
  if (!a) return bottom;
  const alive = claims.filter((c) => c.verdict && c.verdict !== "killed");
  for (const c of alive) if (a.claim_ids.includes(c.id)) wireList.push({ id: `${c.id}-answer`, key: "answer", cls: c.verdict,
    a: { x: COL.ruling[0] + COL.ruling[1], y: c.rulingBox.y + PORT }, b: { x: COL.answer[0], y: PORT } });
  if (a.dissent_ids.length) {
    const top = bottom + 40;
    const box = card("answer", top, on, pick("answer", ""), h("header", {}, h("span", { class: "tag bad", text: "Dissent that came up with the claims" })),
      a.dissent_ids.map((id) => state.challenges[id]).map((d) => h("div", { class: "objection" }, h("span", { class: "id", text: `${d.claim_id} ` }), h("span", { class: "muted", text: `${d.by}: ` }), d.text)));
    bottom = top + box.offsetHeight;
    for (const id of new Set(a.dissent_ids.map((i) => state.challenges[i].claim_id))) {
      const r = state.claims[id].rulingBox;
      wireList.push({ id: `${id}-up`, key: "up", cls: "dissent", a: { x: COL.ruling[0] + COL.ruling[1], y: r.y + r.h - 24 }, b: { x: COL.answer[0], y: top + PORT } });
    }
  }
  return bottom;
}

function drawWires() {
  const routes = routeWires(cardRects, wireList);
  const g = $("wires").firstElementChild;
  g.replaceChildren(...wireList.map((w) => {
    const dx = Math.max(40, Math.abs(w.b.x - w.a.x) / 2);
    const d = routes.has(w.id) ? roundedPath(routes.get(w.id)) : `M ${w.a.x} ${w.a.y} C ${w.a.x + dx} ${w.a.y}, ${w.b.x - dx} ${w.b.y}, ${w.b.x} ${w.b.y}`;
    return s("path", { d, class: `wire ${w.cls}` });
  }));
}

// ------------------------------------------------------------------ canvas: pan and zoom (as in analysis-graph)
const cam = { x: 40, y: 80, z: 0.7 };
let moved = false; // once you move the canvas, new cards no longer re-fit it
function applyView() {
  const c = $("canvas");
  $("world").style.transform = `translate(${cam.x}px, ${cam.y}px) scale(${cam.z})`;
  $("wires").firstElementChild.setAttribute("transform", `translate(${cam.x} ${cam.y}) scale(${cam.z})`);
  c.style.setProperty("--minor", `${GRID * cam.z}px`);
  c.style.setProperty("--major", `${GRID * MAJOR * cam.z}px`);
  c.style.backgroundPosition = `${cam.x}px ${cam.y}px`;
}
function zoomAt(factor, clientX, clientY) {
  const r = $("canvas").getBoundingClientRect();
  const cx = (clientX ?? r.left + r.width / 2) - r.left, cy = (clientY ?? r.top + r.height / 2) - r.top;
  const z = Math.min(2.5, Math.max(0.15, cam.z * factor));
  cam.x = cx - ((cx - cam.x) / cam.z) * z; cam.y = cy - ((cy - cam.y) / cam.z) * z; cam.z = z;
  moved = true;
  applyView();
}
// Everything when you ask for it; otherwise the full width, from the top, so the text stays readable.
function fit(all) {
  const r = $("canvas").getBoundingClientRect(), pad = 30, head = 60;
  if (!r.width) return;
  const wide = (r.width - 2 * pad) / (bounds.w + 40);
  cam.z = Math.min(1.1, Math.max(0.15, all ? Math.min(wide, (r.height - 2 * pad) / (bounds.h + head)) : Math.max(0.6, wide)));
  cam.x = pad + 20 * cam.z; cam.y = 20 + head * cam.z;
  if (all) moved = false;
  applyView();
}
{
  const canvas = $("canvas");
  let drag = null;
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || e.target.closest("button")) return;
    drag = { x: e.clientX, y: e.clientY, cx: cam.x, cy: cam.y, on: e.target.closest("[data-pick]"), far: false };
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.far && Math.abs(dx) + Math.abs(dy) < 5) return;
    drag.far = moved = true;
    canvas.classList.add("panning");
    cam.x = drag.cx + dx; cam.y = drag.cy + dy;
    applyView();
  });
  const up = (e) => {
    const d = drag;
    drag = null;
    canvas.classList.remove("panning");
    if (!d || d.far || e.type === "pointercancel") return;
    if (d.on) d.on.pick(); else if (picked) { picked = null; draw(); }
  };
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? canvas.clientHeight : 1;
    const dx = e.deltaX * unit, dy = e.deltaY * unit;
    if (e.ctrlKey || e.metaKey) return zoomAt(Math.exp(-Math.max(-60, Math.min(60, dy)) * 0.01), e.clientX, e.clientY);
    if (e.shiftKey && !dx) cam.x -= dy; else { cam.x -= dx; cam.y -= dy; }
    moved = true;
    applyView();
  }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] }[e.key];
    if (step) { cam.x += step[0]; cam.y += step[1]; moved = true; applyView(); e.preventDefault(); }
  });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && picked) { picked = null; draw(); } });
  new ResizeObserver(() => { if (state && !moved && !picked) fit(false); }).observe(canvas);
}
applyView();
connect();
