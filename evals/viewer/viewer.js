"use strict";
const $ = selector => document.querySelector(selector);
const runs = $("#runs"), filter = $("#filter"), search = $("#search");
const content = $("#content");
let data, rows, visible, selected, tab = "Response", revision = 0;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action, className) {
  const node = el("button", text, className);
  node.onclick = action;
  return node;
}

function fold(title, ...children) {
  const box = el("details"), body = el("div");
  body.append(...children);
  box.append(el("summary", title), body);
  return box;
}

function label(key) {
  return key.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
}

function fields(obj) {
  const box = el("div");
  for (const [key, value] of Object.entries(obj ?? {})) {
    const name = Array.isArray(obj) ? "#" + (+key + 1) : label(key);
    if (value && typeof value === "object") {
      if (Object.keys(value).length) box.append(fold(name, fields(value)));
      continue;
    }
    const row = el("div", null, "field");
    const display = typeof value === "boolean" ? (value ? "Yes" : "No") : value;
    row.append(el("span", name), el("p", display ?? "—"));
    box.append(row);
  }
  return box;
}

function seconds(value) {
  return value == null ? "—" : value.toFixed(2) + " s";
}

async function get(path) {
  const response = await fetch(path);
  if (!response.ok) throw Error((await response.json()).detail || "Unable to load run");
  return response.json();
}

function stat(name, value, times) {
  const box = el("div", null, "stat"), row = el("div", null, "row");
  row.append(el("b", value));
  if (times?.length) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 100 32");
    const line = document.createElementNS(ns, "polyline");
    const max = Math.max(...times, 0.01);
    line.setAttribute("points", times.map((t,i) => [i*100/times.length, 31-29*t/max]).join(" "));
    line.setAttribute("stroke", "#6254dc");
    line.setAttribute("stroke-width", "2");
    line.setAttribute("fill", "none");
    svg.append(line);
    row.append(svg);
  }
  box.append(el("small", name), row);
  return box;
}

function overview() {
  const captured = rows.filter(r => r.capture);
  const times = captured.map(r => r.capture.seconds).filter(Number.isFinite);
  const checks = data.trace_verification;
  $("#stats").replaceChildren(
    stat("Cases captured", captured.length + " / " + rows.length),
    stat("Avg. latency", seconds(times.length ? times.reduce((a,b) => a+b)/times.length : null), times),
    stat("Verified requests", checks.total == null ? "—" : checks.verified + " / " + checks.total),
    stat("Human labels", rows.filter(r => r.review.human_pass != null).length + " / " + rows.length)
  );
  const metrics = $("#metrics");
  metrics.replaceChildren(fields({model:data.manifest.chat_model,
    traces_read:rows.filter(r => r.review.trace_read).length,
    capture_errors:captured.filter(r => r.capture.error).length}),
    fold("Run settings", fields(data.manifest)));
  const {summary, config, warnings} = data.report;
  if (!summary) {
    metrics.append(el("p","No scored report saved for this run.", "muted"));
    return;
  }
  const values = {};
  for (const [key, v] of Object.entries(summary)) {
    if (v && typeof v === "object" && "mean" in v) {
      const mean = v.mean == null ? "—" : key === "seconds" ? seconds(v.mean) :
        key === "usd" ? "$" + v.mean.toFixed(5) : (100*v.mean).toFixed(1) + "%";
      values[key] = mean + "  (n = " + v.n + ")";
    } else values[key] = v;
  }
  metrics.append(fold("Scored metrics & judge validation", ...warnings.map(w => el("p",w)),
    fields(values), fold("Scoring settings", fields(config))));
}

async function loadRun() {
  const current = ++revision;
  $("#workspace").hidden = true;
  $("#message").textContent = "Loading…";
  try {
    const result = await get("/runs/" + runs.value);
    if (current !== revision) return;
    data = result;
    rows = data.cases.map(c => {
      const capture = data.captures[c.id];
      const outcome = capture?.error ? "error" : capture?.response?.outcome ?? "pending";
      return { ...c, capture, outcome, review:data.review[c.id] ?? {} };
    });
    filter.replaceChildren(new Option("All cases",""),
      ...[...new Set(rows.map(r => r.outcome))].map(v => new Option(label(v),v)),
      new Option("Route mismatch","mismatch"), new Option("Trace unread","unread"),
      new Option("Human fail","failed"));
    search.value = "";
    selected = null;
    tab = "Response";
    $("#summary").open = false;
    overview();
    applyFilters();
    $("#workspace").hidden = false;
    $("#message").textContent = "";
  } catch (error) {
    if (current === revision) $("#message").textContent = error.message;
  }
}

function applyFilters() {
  const q = search.value.trim().toLowerCase(), f = filter.value;
  visible = rows.filter(r => {
    const matches = !f || f === r.outcome || (f === "unread" && !r.review.trace_read) ||
      (f === "failed" && r.review.human_pass === false) ||
      (f === "mismatch" && r.capture?.response && r.route !== r.outcome);
    return matches && [r.id,r.input,r.tag,r.capture?.response?.answer,r.review.note,r.review.mode]
      .some(v => v?.toLowerCase().includes(q));
  });
  $("#count").textContent = visible.length;
  const list = $("#list");
  list.replaceChildren();
  for (const r of visible) {
    const item = button("", () => selectCase(r), "case");
    const line = el("span", null, "row");
    line.append(el("b",r.id), el("span",label(r.outcome),"pill "+r.outcome),
      el("small",seconds(r.capture?.seconds),"push"));
    item.append(line, el("span", r.input, "preview"));
    list.append(item);
  }
  if (!visible.length) list.append(el("p","No matching cases."));
  selectCase(visible.includes(selected) ? selected : visible[0]);
}

function selectCase(r) {
  selected = r;
  $("article").hidden = !r;
  if (!r) return;
  const i = visible.indexOf(r);
  const list = $("#list");
  Array.from(list.children).forEach((item,j) => item.setAttribute("aria-current", i === j));
  const item = list.children[i];
  const delta = item.getBoundingClientRect().top - list.getBoundingClientRect().top;
  if (delta < 0 || delta + item.offsetHeight > list.clientHeight) list.scrollTop += delta - 2;
  const prev = button("‹", () => selectCase(visible[i-1]), "push");
  const next = button("›", () => selectCase(visible[i+1]));
  prev.disabled = !i;
  next.disabled = i === visible.length-1;
  prev.setAttribute("aria-label","Previous case");
  next.setAttribute("aria-label","Next case");
  $("#heading").replaceChildren(el("h2",r.id), el("span",r.tag,"pill"),prev,next);
  showTab(tab);
}

function answer(text) {
  const p = el("p");
  text.split("**").forEach((part,i) => p.append(i%2 ? el("strong",part) : part));
  return p;
}

function response(r, c) {
  const prompt = el("div",null,"question");
  prompt.append(el("h3","Founder question"),el("p",r.input));
  if (r.setup.length) content.append(fold("Setup turns",fields(r.setup)));
  content.append(prompt, el("h3","Reference answer"),el("p",r.expected_output),
    el("h3","Agent answer"),answer(c.response?.answer ?? c.error ?? "Awaiting capture"),
    fold("Case notes & intake", fields({review_note:r.review_note, intake:c.intake,usage:c.response?.usage ?? c.usage})));
}

function evidence(r,c) {
  content.append(fields({required_sections:r.sections.join(", ") || "None",web_policy:r.web}));
  if (!c.calls?.length) content.append(el("p","No tool calls recorded."));
  for (const [i,call] of (c.calls ?? []).entries()) {
    content.append(el("h3", (i+1)+". "+call.name),fields(call.args));
    for (const hit of call.hits ?? []) {
      const labels = [hit.citation ?? hit.chunk_id, hit.heading, hit.score?.toFixed(3)];
      if (hit.rrf_score != null) labels.push("RRF " + hit.rrf_score.toFixed(6));
      content.append(fold(labels.filter(Boolean).join(" · "),fields(hit)));
    }
    content.append(fold("Full tool result",el("p",call.result)));
  }
  content.append(fields({web_sources:c.response?.web_sources}));
}

async function trace(r,c) {
  const checks = data.trace_verification.checks?.filter(x => x.id === r.id);
  content.append(fields({verification:checks?.map(x => x.status).join(", ") || "Unchecked",
    request_id:c.response?.usage?.request_id ?? c.usage?.request_id}));
  if (checks?.length) content.append(fold("Verification details",fields(checks)));
  const box = el("div","Loading local trace…");
  content.append(box);
  try {
    const result = await get("/runs/"+runs.value+"/trace/"+r.id);
    box.replaceChildren();
    if (!result.turns?.length) box.textContent = "No local trace saved.";
    for (const turn of result.turns ?? []) {
      box.append(el("h3", (turn.target ? "Target" : "Setup")+" · "+seconds(turn.seconds)),el("p",turn.question));
      for (const span of turn.spans) {
        box.append(fold([span.stage ?? span.name,span.kind,seconds(span.seconds)].join(" · "),fields(span)));
      }
      const {spans, ...details} = turn;
      box.append(fold("Turn details",fields(details)));
    }
  } catch(error) { box.textContent = error.message; }
}

function scoring(r) {
  const score = data.report.scores?.find(s => s.id === r.id);
  const judge = data.judgments[r.id];
  content.append(el("h3","Human review"),fields({trace_read:r.review.trace_read,
    human_pass:r.review.human_pass ?? "Unlabeled",mode:r.review.mode || "—",note:r.review.note || "—"}),
    el("h3","Judge"),judge ? fields({model:data.judge.model,threshold:data.judge.threshold,
      score:judge.score,pass:judge.pass,reason:judge.reason}) : el("p","No judgment saved."),
    el("h3","Report"),score ? fields({custom_check:data.report.config.custom,...score}) : el("p","No scores saved."));
}

const tabs = {Response:response, Evidence:evidence, Trace:trace, Scores:scoring};
function showTab(name) {
  tab = name;
  $("nav").replaceChildren(...Object.keys(tabs).map(key => {
    const btn = button(key, () => showTab(key));
    btn.setAttribute("aria-current",key === tab);
    return btn;
  }));
  content.replaceChildren();
  content.scrollTop = 0;
  const r = selected;
  const route = el("p","Expected "+r.route+"  →  "+r.outcome+"    ·    "+seconds(r.capture?.seconds),"muted");
  if (r.route !== r.outcome) route.className = "error";
  content.append(route);
  tabs[name](r,r.capture ?? {});
}

runs.onchange = loadRun;
filter.onchange = search.oninput = applyFilters;
get("/runs").then(names => {
  if (!names.length) {
    $("#message").textContent = "No saved runs found in evals/runs/.";
    return;
  }
  runs.replaceChildren(...names.map(name => new Option(name,name)));
  if (names.includes("baseline")) runs.value = "baseline";
  return loadRun();
}).catch(error => $("#message").textContent = error.message);
