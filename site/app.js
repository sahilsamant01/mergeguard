"use strict";
// Paths and test names come from pull requests: untrusted text. They only ever go in through textContent.

const EXAMPLE = { repo: "sympy", pr: 29323 };
const RULES = {
  "changed": "Changed in this pull request",
  "imports": "Imports a changed file",
  "reads files": "Reads files from disk, so it may depend on anything",
  "unparseable": "Could not be read, so it always runs",
};
const REASONS = {
  "empty selection": "nothing it changed is linked to a test",
  "hub module changed": "a widely imported file changed",
  "unmapped file (config)": "a config file changed",
  "unmapped file (other)": "a file type it does not know changed",
  "changed file does not parse": "a changed file could not be read",
  "source file deleted or renamed": "a source file was deleted or renamed",
};
const STRATEGIES = {  // the random row closest to MergeGuard's saving, and the file-name rule's best level
  sympy: [["full", "Run everything"], ["random30", "Random 30% of test files"], ["path2", "Match file names"], ["d1", "Follow imports only"], ["s1", "MergeGuard"]],
  rich: [["full", "Run everything"], ["random70", "Random 70% of test files"], ["path1", "Match file names"], ["d1", "Follow imports only"], ["s1", "MergeGuard"]],
};
const SHOWN = 8;

const $ = (id) => document.getElementById(id);
const state = { repo: EXAMPLE.repo, commit: null };
const data = {};

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("aria-") || k === "scope" || k === "role") node.setAttribute(k, v);
    else node[k] = v;
  }
  node.append(...children);  // strings become text nodes, never HTML
  return node;
}

const link = (href, text) => el("a", { href }, text);
const plural = (n, one, many = one + "s") => `${n.toLocaleString("en")} ${n === 1 ? one : many}`;
const percent = (x) => `${(100 * x).toFixed(1)}%`;
const count = (x) => (Number.isInteger(x) ? String(x) : x.toFixed(1));
const picks = (c) => Object.values(c.picked).reduce((n, ids) => n + ids.length, 0);
const caughtBy = (c, rule) => c.caught[rule];

function duration(s) {
  if (s < 1) return "under 1 second";
  if (s < 90) return plural(Math.round(s), "second");
  return plural(Math.round(s / 60), "minute");
}

function cells(node, total, picked, all) {
  node.replaceChildren(...Array.from({ length: total }, (_, i) => el("i", all || i < picked ? { class: "pick" } : {})));
}

function matches(c, filter, words) {
  if (filter === "failing" && !c.failing) return false;
  if ((filter === "full" || filter === "select") && c.mode !== filter) return false;
  if (!words) return true;
  return c.prs.some((p) => String(p).includes(words.replace(/^#/, ""))) || c.changed.some(([, p]) => p.toLowerCase().includes(words));
}

function summary(c) {
  const what = c.mode === "full" ? "Ran everything" : `Picked ${picks(c)} of ${plural(c.test_files, "test file")}`;
  if (!c.failing) return what;
  return `${what}, ${caughtBy(c, "s1") ? "caught the failure" : "missed the failure"}`;
}

function renderList() {
  const d = data[state.repo];
  if (!d) return;
  const found = d.commits.filter((c) => matches(c, $("filter").value, $("search").value.trim().toLowerCase()));
  $("count").textContent = found.length ? `${plural(found.length, "commit")} of ${d.commits.length}` : "No commits match. Try another filter or a shorter search.";
  $("list").replaceChildren(...found.map((c) => {
    const button = el("button", { type: "button" },
      el("b", {}, c.prs.map((p) => `#${p}`).join(", ")),
      el("span", { class: "file" }, c.changed.length ? c.changed[0][1] + (c.n_changed > 1 ? ` and ${c.n_changed - 1} more` : "") : "no changed files"),
      el("span", { class: "sum" }, summary(c)));
    button.setAttribute("aria-current", String(c === state.commit));
    button.addEventListener("click", () => {
      state.commit = c;
      for (const b of $("list").querySelectorAll("button")) b.setAttribute("aria-current", String(b === button));
      renderDetail();
    });
    return el("li", {}, button);
  }));
  if (!found.includes(state.commit)) {
    state.commit = found[0] || null;
    const first = $("list").querySelector("button");
    if (first) first.setAttribute("aria-current", "true");
  }
  renderDetail();
}

function pathList(items) {
  const row = ([note, path]) => el("li", {}, path, note ? el("em", {}, ` (${note})`) : "");
  const out = [el("ul", {}, ...items.slice(0, SHOWN).map(row))];
  if (items.length > SHOWN) {
    out.push(el("details", {}, el("summary", {}, `Show ${items.length - SHOWN} more`), el("ul", {}, ...items.slice(SHOWN).map(row))));
  }
  return out;
}

function renderDetail() {
  const d = data[state.repo], c = state.commit, box = $("detail");
  if (!c) { box.replaceChildren(el("p", {}, "Choose a commit from the list.")); return; }
  const full = c.mode === "full";
  const grid = el("div", { class: "cells", role: "img", "aria-label": full ? `All ${c.test_files} test files ran.` : `${picks(c)} of ${c.test_files} test files picked.` });
  cells(grid, c.test_files, picks(c), full);

  const heading = el("h2", {}, "Pull request ");
  c.prs.forEach((p, i) => heading.append(i ? ", " : "", link(`https://github.com/${d.repo}/pull/${p}`, `#${p}`)));
  const parts = [
    heading,
    el("p", { class: "meta" }, "Commit ", link(`https://github.com/${d.repo}/commit/${c.sha}`, c.sha.slice(0, 7))),
    el("p", { class: "verdict" }, full
      ? `MergeGuard ran everything, because ${REASONS[c.reason] || c.reason}.`
      : `MergeGuard picked ${plural(picks(c), "test file")} of ${c.test_files}: ${duration(c.seconds_run)} of tests instead of ${duration(c.seconds)}.`),
    grid,
    el("p", { class: "legend" }, el("span", { class: "ran" }, `${full ? c.test_files : picks(c)} ran`),
      ...(full ? [] : [el("span", { class: "skipped" }, `${c.test_files - picks(c)} skipped`)])),
    el("p", { class: "key" }, "Each square is a test file. Teal ones ran."),
  ];

  if (c.failing) {
    const missed = [["d1", "following imports only"], ["path2", "matching file names"]].filter(([k]) => !caughtBy(c, k)).map(([, name]) => name);
    const box2 = el("div", { class: "outcome" },
      el("h3", {}, `This change broke ${plural(c.n_failing, "test")}`), ...pathList(c.failing.map((t) => ["", t])),
      el("p", {}, caughtBy(c, "s1") ? "MergeGuard's run would have caught it." : "MergeGuard would have missed it."));
    if (missed.length) box2.append(el("p", {}, `Simpler rules that would have missed it: ${missed.join(" and ")}.`));
    parts.push(box2);
  }

  parts.push(el("h3", {}, plural(c.n_changed, "changed file")), ...pathList(c.changed));
  if (c.n_changed > c.changed.length) parts.push(el("p", { class: "key" }, `Only the first ${c.changed.length} are listed.`));
  for (const [rule, title] of Object.entries(RULES)) {
    if (c.picked[rule]) parts.push(el("h3", {}, `${title} (${c.picked[rule].length})`), ...pathList(c.picked[rule].map((i) => ["", d.test_paths[i]])));
  }
  box.replaceChildren(...parts);
}

function renderTable(name) {
  const d = data[name], rows = d.results.heldout, s1 = rows.s1;
  const bar = (x) => { const i = el("i"); i.style.width = percent(x); return el("span", { class: "bar", "aria-hidden": "true" }, i); };
  return el("div", {},
    el("h3", {}, name),
    el("table", {},
      el("caption", {}, `${s1.commits} commits, ${s1.failing} with a failure. MergeGuard ran everything on ${s1.fallbacks} of them.`),
      el("thead", {}, el("tr", {}, ...["How tests are picked", "Test time saved", "Failures caught"].map((t) => el("th", { scope: "col" }, t)))),
      el("tbody", {}, ...STRATEGIES[name].map(([key, label]) => el("tr", key === "s1" ? { class: "ours" } : {},
        el("th", { scope: "row" }, label),
        el("td", {}, percent(rows[key].saved), bar(rows[key].saved)),
        el("td", {}, `${count(rows[key].caught)} of ${rows[key].failing}`, bar(rows[key].caught / rows[key].failing)))))),
    ...(d.caveat ? [el("p", { class: "key" }, "These 4 failures were seen during an early pilot, before any rule existed. Nothing was tuned on them.")] : []));
}

function addCopyButtons() {
  for (const pre of document.querySelectorAll(".setup pre")) {
    const wrap = el("div", { class: "code" }), button = el("button", { type: "button", class: "copy" }, "Copy");
    pre.replaceWith(wrap);
    wrap.append(pre, button);
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(pre.textContent);
        button.textContent = "Copied";
      } catch {
        getSelection().selectAllChildren(pre);
        button.textContent = "Selected";
      }
      setTimeout(() => { button.textContent = "Copy"; }, 2000);
    });
  }
}

async function load(name) {
  const r = await fetch(`data/${name}.json`);
  if (!r.ok) throw new Error(`${name}: ${r.status}`);
  data[name] = await r.json();
}

function startExplorer() {
  state.commit = data[EXAMPLE.repo].commits.find((c) => c.failing && c.prs.includes(EXAMPLE.pr));
  $("filter").addEventListener("change", renderList);
  $("search").addEventListener("input", renderList);
  for (const b of document.querySelectorAll("[data-repo]")) {
    b.addEventListener("click", () => {
      state.repo = b.dataset.repo;
      state.commit = null;
      for (const o of document.querySelectorAll("[data-repo]")) o.setAttribute("aria-pressed", String(o === b));
      renderList();
    });
  }
  renderList();
}

// Every page loads this file; each part runs only where its elements exist.
async function start() {
  const header = document.querySelector(".top"), stuck = () => header.classList.toggle("scrolled", scrollY > 8);
  addEventListener("scroll", stuck, { passive: true });
  stuck();
  addCopyButtons();
  const hero = $("hero-cells"), box = $("detail") || $("tables");
  if (hero) cells(hero, Number(hero.dataset.total), Number(hero.dataset.picked), false);
  if (!box) return;
  try {
    await Promise.all(["sympy", "rich"].map(load));
  } catch {
    box.replaceChildren(el("p", {}, "The data could not be loaded. Reload the page, or read the reports on GitHub."));
    return;
  }
  if ($("tables")) $("tables").replaceChildren(renderTable("sympy"), renderTable("rich"));
  if ($("detail")) startExplorer();
}

start();
