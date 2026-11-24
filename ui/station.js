"use strict";
// Станция в интерфейсе: сводка, проекты (обзор, журнал, знания, доступы), скилы и агенты, поиск, запуск проверок.
// Весь текст — через textContent / h(); Markdown собирается в DOM без innerHTML.

const ST = { ov: null, proj: null, pid: null, ptab: "overview", kfile: null, pq: "", pfilter: "active",
  sk: null, skfile: "SKILL.md", dirty: false };

// ---------- мелочи
function ago(ts) {
  if (!ts) return "—";
  const d = new Date(ts.replace(" ", "T")); const s = (Date.now() - d) / 1000;
  if (isNaN(s)) return ts;
  if (s < 60) return "только что";
  if (s < 3600) return `${Math.round(s / 60)} мин назад`;
  if (s < 86400) return `${Math.round(s / 3600)} ч назад`;
  if (s < 172800) return "вчера";
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
}
const sha = (c) => (c ? c.slice(0, 7) : "—");
function firstLine(t) { return (t || "").split("\n").map(x => x.replace(/^[#>*\-\s]+/, "").trim()).find(Boolean) || ""; }
function guard() { return !ST.dirty || confirm("Есть несохранённые изменения. Уйти без сохранения?"); }
function setDirty(v) { ST.dirty = v; }
window.addEventListener("beforeunload", (e) => { if (ST.dirty) { e.preventDefault(); e.returnValue = ""; } });
function copyText(t) { navigator.clipboard.writeText(t).then(() => toast("Скопировано")); }

// ---------- Markdown → DOM
function mdInline(s) {
  const out = []; const re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\([^)\s]+\))|(\*[^*\s][^*]*\*)/g;
  let last = 0, m;
  while ((m = re.exec(s))) {
    if (m.index > last) out.push(s.slice(last, m.index));
    const t = m[0];
    if (m[1]) out.push(h("code", {}, t.slice(1, -1)));
    else if (m[2]) out.push(h("strong", {}, mdInline(t.slice(2, -2))));
    else if (m[3]) {
      const mm = t.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
      out.push(/^https?:\/\//i.test(mm[2]) ? h("a", { href: mm[2], target: "_blank", rel: "noopener noreferrer" }, mm[1])
        : h("span", { class: "mdlink", title: mm[2] }, mm[1]));
    } else if (m[4]) out.push(h("em", {}, t.slice(1, -1)));
    last = re.lastIndex;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}
function mdList(items) {
  const top = h(items[0].ord ? "ol" : "ul"); const stack = [{ lvl: items[0].lvl, el: top }]; let lastLi = null;
  for (const it of items) {
    while (stack.length > 1 && it.lvl < stack[stack.length - 1].lvl) stack.pop();
    if (it.lvl > stack[stack.length - 1].lvl && lastLi) { const sub = h(it.ord ? "ol" : "ul"); lastLi.append(sub); stack.push({ lvl: it.lvl, el: sub }); }
    const task = it.text.match(/^\[([ xX])\]\s+(.*)$/);
    const li = task ? h("li", { class: "task" }, h("span", { class: "box" }, task[1] === " " ? "☐" : "☑"), " ", mdInline(task[2])) : h("li", {}, mdInline(it.text));
    stack[stack.length - 1].el.append(li); lastLi = li;
  }
  return top;
}
function md(text) {
  const el = h("div", { class: "md" });
  let lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  if (lines[0] === "---") {
    const end = lines.indexOf("---", 1);
    if (end > 0) {
      el.append(h("table", { class: "fm" }, lines.slice(1, end).filter(l => /^\w[\w-]*:/.test(l)).map(l => {
        const i = l.indexOf(":"); return h("tr", {}, h("td", {}, l.slice(0, i)), h("td", {}, l.slice(i + 1).trim()));
      })));
      lines = lines.slice(end + 1);
    }
  }
  const special = (l) => /^```|^#{1,6}\s|^\s*\||^\s*>|^\s*([-*]|\d+\.)\s+|^\s*(---|\*\*\*)\s*$/.test(l);
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^```/.test(l)) { const buf = []; i++; while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]); i++; el.append(h("pre", {}, h("code", {}, buf.join("\n")))); continue; }
    if (/^#{1,6}\s/.test(l)) { const n = l.match(/^#+/)[0].length; el.append(h("h" + n, {}, mdInline(l.replace(/^#+\s*/, "")))); i++; continue; }
    if (/^\s*(---|\*\*\*)\s*$/.test(l)) { el.append(h("hr")); i++; continue; }
    if (/^\s*\|/.test(l)) {
      const rows = []; while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      const body = rows.filter(r => !(/^[\s|:-]+$/.test(r) && r.includes("-")));  // без строки-разделителя |---|
      const [head, ...rest] = body;
      el.append(h("table", { class: "mdt" }, h("thead", {}, h("tr", {}, cells(head).map(c => h("th", {}, mdInline(c))))),
        h("tbody", {}, rest.map(r => h("tr", {}, cells(r).map(c => h("td", {}, mdInline(c))))))));
      continue;
    }
    if (/^\s*>/.test(l)) { const buf = []; while (i < lines.length && /^\s*>/.test(lines[i])) buf.push(lines[i++].replace(/^\s*>\s?/, "")); el.append(h("blockquote", {}, md(buf.join("\n")))); continue; }
    if (/^\s*([-*]|\d+\.)\s+/.test(l)) {
      const items = [];
      while (i < lines.length && (/^\s*([-*]|\d+\.)\s+/.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && items.length))) {
        const m = lines[i].match(/^(\s*)([-*]|\d+\.)\s+(.*)$/);
        if (m) items.push({ lvl: Math.floor(m[1].length / 2), ord: /\d/.test(m[2]), text: m[3] });
        else items[items.length - 1].text += " " + lines[i].trim();
        i++;
      }
      el.append(mdList(items)); continue;
    }
    if (!l.trim()) { i++; continue; }
    const buf = []; while (i < lines.length && lines[i].trim() && !special(lines[i])) buf.push(lines[i++].trim());
    el.append(h("p", {}, mdInline(buf.join(" "))));
  }
  return el;
}

// ---------- данные
async function loadOverview() { ST.ov = await api("/api/station/overview", {}); return ST.ov; }
async function loadProject(id) { ST.proj = await api("/api/station/project", { id }); ST.pid = id; return ST.proj; }
function stationGo(tab, opts = {}) {
  if (!guard()) return;
  setDirty(false);
  S.tab = tab;
  if (opts.pid !== undefined) ST.pid = opts.pid;
  if (opts.ptab) ST.ptab = opts.ptab;
  if (opts.kfile !== undefined) ST.kfile = opts.kfile;
  if (opts.sk !== undefined) { ST.sk = opts.sk; ST.skfile = opts.skfile || (opts.sk && opts.sk.kind === "skill" ? "SKILL.md" : null); }
  render();
}
function loading(fn) {
  const wrap = h("div", {}, h("p", { class: "muted pad" }, "Загрузка…"));
  Promise.resolve().then(fn).then(kids => wrap.replaceChildren(...[].concat(kids).filter(Boolean)))
    .catch(e => wrap.replaceChildren(h("p", { class: "err pad" }, e.message)));
  return wrap;
}
function checksBadge(p) {
  if (!p.checks.length) return h("span", { class: "muted" }, "—");
  const ok = p.checks.filter(c => c.ok).length;
  return h("span", { class: ok === p.checks.length ? "ok" : "bad", title: p.checks.map(c => `${c.ok ? "✓" : "✗"} ${c.name}`).join("\n") },
    ok === p.checks.length ? `✓ ${ok}/${p.checks.length}` : `✗ ${ok}/${p.checks.length}`);
}
function gitBadge(p) {
  if (!p.git || !p.git.git) return h("span", { class: "muted" }, "нет git");
  return h("span", { class: "mono" }, sha(p.git.commit), p.git.clean ? null : h("span", { class: "chip warn", title: (p.git.dirty || []).join("\n") }, "изменения"));
}
function lastDeploy(p) {
  const a = p.actions_done || {}; const k = Object.keys(a).filter(x => x !== "prod-check").sort((x, y) => (a[y].at > a[x].at ? 1 : -1))[0];
  return k ? h("span", {}, `${k} · ${ago(a[k].at)} · `, h("span", { class: "mono" }, sha(a[k].commit))) : h("span", { class: "muted" }, "—");
}

// ---------- СТАНЦИЯ
function viewStation() {
  return h("div", { class: "wide" }, loading(async () => {
    const ov = await loadOverview();
    const ps = [...ov.projects].sort((a, b) => (b.updated > a.updated ? 1 : -1));
    const act = ps.filter(p => p.status === "active");
    const stat = (n, label, cls) => h("div", { class: "stat " + (cls || "") }, h("b", {}, String(n)), h("span", {}, label));
    const nextAll = ps.filter(p => p.next.length);
    return [
      h("div", { class: "row between" }, h("h1", { class: "page" }, "Станция"),
        h("button", { class: "btn primary", onclick: () => newProject() }, "+ Новый проект")),
      h("div", { class: "stats" },
        stat(act.length, "активных проектов"),
        stat(ps.filter(p => p.lock).length, "сейчас в работе", ps.some(p => p.lock) ? "info" : ""),
        stat(ps.filter(p => p.checks.length && p.checks.some(c => !c.ok)).length, "проверки не пройдены для текущего кода"),
        stat(ps.filter(p => p.git && p.git.git && !p.git.clean).length, "с незакоммиченными изменениями"),
        stat(nextAll.reduce((n, p) => n + p.next.length, 0), "открытых пунктов «Дальше»", nextAll.length ? "warn" : "")),
      h("div", { class: "card" }, h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, ["Проект", "Статус", "Сейчас", "Код", "Проверки", "Последнее действие", "Последняя запись"].map(t => h("th", {}, t)))),
        h("tbody", {}, ps.length ? ps.map(p => h("tr", { class: "click", onclick: () => stationGo("projects", { pid: p.id, ptab: "overview" }) },
          h("td", {}, h("div", { class: "t" }, p.title), h("div", { class: "s" }, p.client || p.id)),
          h("td", {}, statusBadge(p.status)),
          h("td", {}, p.lock ? h("span", { class: "chip info", title: p.lock.task || "" }, p.lock.by) : h("span", { class: "muted" }, "свободен")),
          h("td", {}, gitBadge(p)), h("td", {}, checksBadge(p)), h("td", {}, lastDeploy(p)),
          h("td", { class: "last" }, p.last_entry ? [h("span", { class: "muted" }, `${ago(p.last_entry.at)} · ${p.last_entry.by || "—"}: `), firstLine(p.last_entry.text)] : "—")))
          : h("tr", {}, h("td", { colspan: 7, class: "muted" }, "Проектов пока нет — «+ Новый проект»."))))),
      ov.orphan_groups.length ? h("div", { class: "card pad" }, h("h2", {}, "Проекты в сейфе без библиотеки"),
        h("p", { class: "muted" }, "Есть доступы, но нет описания, журнала и правил. Зарегистрируйте папку с кодом — появится библиотека."),
        ov.orphan_groups.map(g => h("div", { class: "row between line" }, h("span", {}, g.title, " ", h("code", {}, g.name)),
          h("button", { class: "btn small", onclick: () => newProject({ id: g.name, title: g.title, folder: g.folder }) }, "Зарегистрировать")))) : null,
      h("div", { class: "cols" },
        h("div", { class: "card pad" }, h("h2", {}, "Дальше — по всем проектам"),
          nextAll.length ? nextAll.map(p => h("div", { class: "next-block" },
            h("button", { class: "link", onclick: () => stationGo("projects", { pid: p.id, ptab: "overview" }) }, p.title),
            h("ul", {}, p.next.map(x => h("li", {}, mdInline(x))))))
            : h("p", { class: "muted" }, "Открытых пунктов нет. Их берём из раздела «Дальше» последней записи журнала проекта.")),
        h("div", { class: "card pad" }, h("h2", {}, "Документы станции"),
          ov.docs.map(d => h("button", { class: "file", onclick: () => openFileModal("doc", "", d.path) }, h("span", {}, d.path), h("span", { class: "muted" }, ago(d.mtime)))),
          h("h2", { class: "mt" }, "Память оркестратора"),
          h("p", { class: "muted small" }, "Что Claude помнит о вас и станции между разговорами (сессии в папке станции)."),
          ov.memory.length ? ov.memory.map(d => h("button", { class: "file", onclick: () => openFileModal("memory", "", d.path) }, h("span", {}, d.path), h("span", { class: "muted" }, ago(d.mtime))))
            : h("p", { class: "muted" }, "Пусто."))),
    ];
  }));
}

// ---------- ПРОЕКТЫ
function viewProjects() {
  return h("main", { class: "ws" }, loading(async () => {
    const ov = await loadOverview();
    let list = [...ov.projects].sort((a, b) => (b.updated > a.updated ? 1 : -1));
    if (!ST.pid && list.length) ST.pid = list[0].id;
    const listBox = h("div", { class: "list" });
    const q = h("input", { type: "text", placeholder: "Поиск проекта…", value: ST.pq, oninput: (e) => { ST.pq = e.target.value; fill(); } });
    const filters = [["active", "Активные"], ["paused", "Пауза"], ["closed", "Закрытые"], ["all", "Все"]];
    const chips = h("div", { class: "chips" }, filters.map(([k, l]) => h("button", { class: "chip" + (ST.pfilter === k ? " on" : ""), onclick: () => { ST.pfilter = k; render(); } }, l)));
    function fill() {
      const qq = ST.pq.toLowerCase();
      const items = list.filter(p => (ST.pfilter === "all" || p.status === ST.pfilter) && (!qq || (p.title + " " + p.id + " " + p.client).toLowerCase().includes(qq)));
      listBox.replaceChildren(...(items.length ? items.map(p => h("button", { class: "item" + (p.id === ST.pid ? " on" : ""), onclick: () => stationGo("projects", { pid: p.id }) },
        h("div", { class: "row between" }, h("span", { class: "t" }, p.title), h("span", { class: "s" }, ago(p.updated))),
        h("div", { class: "s" }, p.client || p.id),
        h("div", { class: "row tags" }, p.lock ? h("span", { class: "chip info" }, "в работе") : null,
          p.git && p.git.git && !p.git.clean ? h("span", { class: "chip warn" }, "изменения") : null,
          p.checks.length && p.checks.some(c => !c.ok) ? h("span", { class: "chip bad" }, "проверки") : null,
          p.next.length ? h("span", { class: "chip" }, `дальше: ${p.next.length}`) : null)))
        : [h("div", { class: "empty" }, list.length ? "Ничего не найдено." : "Проектов пока нет.")]));
    }
    fill();
    const side = h("div", { class: "card side" }, h("div", { class: "side-head" }, h("h2", {}, "Проекты"),
      h("button", { class: "btn small", onclick: () => newProject() }, "+ Новый")), h("div", { class: "pad-s" }, q, chips), listBox);
    const detail = ST.pid ? h("div", { class: "card detail" }, loading(() => projectDetail(ST.pid))) : h("div", { class: "card detail" }, h("p", { class: "muted" }, "Выберите проект."));
    return [side, detail];
  }));
}

async function projectDetail(id) {
  const p = await loadProject(id);
  const g = S.groups.find(x => x.name === p.vault_group);
  const tabs = [["overview", "Обзор"], ["journal", `Журнал · ${p.journal.length}`], ["knowledge", "Знания"],
    ["access", `Доступы · ${g ? g.secrets.length : 0}`]];
  const tabBody = ST.ptab === "journal" ? projJournal(p) : ST.ptab === "knowledge" ? projKnowledge(p)
    : ST.ptab === "access" ? projAccess(p, g) : projOverview(p);
  return [
    h("div", { class: "row between" },
      h("div", {}, h("h1", {}, p.title), h("div", { class: "row" }, h("code", {}, p.id), statusBadge(p.status), p.client ? h("span", { class: "muted" }, p.client) : null)),
      h("div", { class: "row" }, h("button", { class: "btn small", onclick: () => { setDirty(false); stationGo("projects", {}); } }, "Обновить"))),
    h("div", { class: "kv tight" },
      h("div", {}, "Папка кода"), h("div", { class: "row" }, h("span", { class: "mono" }, p.folder || "—"), p.folder ? h("button", { class: "btn small ghost", onclick: () => copyText(p.folder) }, "копировать") : null),
      h("div", {}, "Репозиторий"), h("div", {}, p.repo ? h("a", { href: p.repo, target: "_blank", rel: "noopener noreferrer" }, p.repo) : "—")),
    h("nav", { class: "subtabs" }, tabs.map(([k, l]) => h("button", { class: ST.ptab === k ? "on" : "", onclick: () => stationGo("projects", { ptab: k }) }, l))),
    tabBody,
  ];
}

function projOverview(p) {
  const card = (title, ...kids) => h("div", { class: "card pad" }, h("h3", {}, title), ...kids);
  const checks = card("Проверки",
    p.checks.length ? p.checks.map(c => h("div", { class: "line" }, h("div", { class: "row between" }, h("b", {}, c.name),
      c.ok ? h("span", { class: "ok" }, `✓ пройдена для ${sha(p.git.commit)}`) : h("span", { class: "bad" }, c.stamp_commit ? `✗ последняя — для ${sha(c.stamp_commit)}` : "✗ не запускалась")),
      h("div", { class: "mono s" }, c.cmd)))
      : h("p", { class: "muted" }, "Проверок нет. Их задают в карточке проекта (Знания → Карточка)."),
    p.checks.length ? h("button", { class: "btn", onclick: () => runJob({ kind: "check", id: p.id }, "Проверки " + p.title) }, "Запустить проверки") : null);
  const actions = card("Действия",
    Object.keys(p.gates).length ? Object.entries(p.gates).map(([name, gt]) => {
      const cfg = gt.cfg; const cond = [];
      if (cfg.requires) cond.push("проверки: " + cfg.requires.join(", "));
      if (cfg.clean) cond.push("без незакоммиченных изменений");
      if (cfg.hours) cond.push("время: " + cfg.hours);
      if (cfg.days) cond.push("дни: " + cfg.days.join(", "));
      return h("div", { class: "line" },
        h("div", { class: "row between" }, h("b", {}, name), gt.last ? h("span", { class: "muted s" }, `последний раз ${ago(gt.last.at)} · ${sha(gt.last.commit)} · ${gt.last.by || ""}`) : null),
        h("div", {}, cfg.description || ""),
        cond.length ? h("div", { class: "muted s" }, "Условия: " + cond.join("; ")) : null,
        gt.fails.length ? h("ul", { class: "fails" }, gt.fails.map(f => h("li", {}, f))) : h("div", { class: "ok s" }, "✓ сейчас можно запускать"),
        h("div", { class: "row" },
          h("button", { class: "btn small", onclick: () => runJob({ kind: "do", id: p.id, name, dry: true }, `Пробный запуск: ${name}`) }, "Пробный запуск"),
          h("button", { class: "btn small primary", disabled: gt.fails.length ? true : null, onclick: () => confirmRun(p, name) }, "Выполнить…")));
    }) : h("p", { class: "muted" }, "Действий нет."),
    p.guard && p.guard.secrets ? h("p", { class: "muted s" }, `Доступы ${p.guard.secrets.join(", ")} выдаются только через: ${(p.guard.allow || ["do"]).map(x => "vault " + x).join(", ")}.`) : null);
  const state = card("Сейчас",
    h("div", { class: "line" }, "Код: ", gitBadge(p), p.git && p.git.dirty && p.git.dirty.length ? h("div", { class: "mono s muted" }, p.git.dirty.join("\n")) : null),
    p.lock ? h("div", { class: "line" }, h("span", { class: "chip info" }, "в работе"), ` ${p.lock.by}`, p.lock.task ? ` — ${p.lock.task}` : "", h("span", { class: "muted s" }, ` с ${ago(p.lock.at)}`),
      h("button", { class: "btn small", onclick: async () => { if (!confirm(`Снять занятость «${p.lock.by}»? Делайте это, только если исполнитель точно закончил.`)) return; await api("/api/station/release", { id: p.id }); stationGo("projects", {}); } }, "Освободить"))
      : h("div", { class: "line muted" }, "Свободен — никто не работает над проектом."));
  const next = card("Дальше", p.next.length ? h("ul", {}, p.next.map(x => h("li", {}, mdInline(x)))) : h("p", { class: "muted" }, "Открытых пунктов нет."));
  const recent = card("Последние записи журнала",
    p.journal.slice(0, 3).map(e => entryView(e)),
    h("button", { class: "btn small", onclick: () => stationGo("projects", { ptab: "journal" }) }, "Весь журнал →"));
  return h("div", { class: "cards" }, h("div", {}, state, checks, actions), h("div", {}, next, recent));
}

function entryView(e) {
  return h("div", { class: "entry" }, h("div", { class: "row" }, h("b", {}, e.at), h("span", { class: "chip" + (e.by === "я" ? " info" : "") }, e.by || "—")), md(e.text));
}

function projJournal(p) {
  const ta = h("textarea", { placeholder: "Новая запись: что сделано, что решили, что дальше… (Markdown)", oninput: (e) => setDirty(!!e.target.value.trim()) });
  const authors = [...new Set(p.journal.map(e => e.by).filter(Boolean))];
  let who = "";
  const listEl = h("div");
  const fillList = () => listEl.replaceChildren(...p.journal.filter(e => !who || e.by === who).map(entryView));
  fillList();
  const sel = h("select", { onchange: (e) => { who = e.target.value; fillList(); } }, h("option", { value: "" }, "все авторы"), authors.map(a => h("option", { value: a }, a)));
  return h("div", {},
    h("div", { class: "card pad compose" }, ta, h("div", { class: "row between" }, h("span", { class: "muted s" }, "Запись попадёт в журнал проекта с автором «я». Ctrl+Enter — записать."),
      h("button", { class: "btn primary", onclick: save }, "Записать"))),
    h("div", { class: "row between mt" }, h("span", { class: "muted" }, `${p.journal.length} записей`), sel),
    listEl);
  async function save() {
    if (!ta.value.trim()) return;
    await api("/api/station/journal/add", { id: p.id, text: ta.value }); setDirty(false); toast("Записано"); stationGo("projects", {});
  }
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.ctrlKey) save(); });
}

const KNOW_GROUPS = [
  ["Основное", f => ["README.md", "rules.md"].includes(f), { "README.md": "Описание проекта", "rules.md": "Правила проекта" }],
  ["Заметки", f => f.startsWith("notes/"), {}],
  ["Память Claude", f => f.startsWith("memory/"), {}],
  ["Журнал (файлом)", f => f === "journal.md", { "journal.md": "journal.md" }],
  ["Правила станции для проекта", f => f === "project.json" || f.startsWith("actions/"), { "project.json": "Карточка: проверки, действия, охрана" }],
];
function projKnowledge(p) {
  if (!ST.kfile || !p.files.some(f => f.path === ST.kfile)) ST.kfile = p.files.some(f => f.path === "README.md") ? "README.md" : (p.files[0] || {}).path;
  const tree = h("div", { class: "tree" }, KNOW_GROUPS.map(([title, test, names]) => {
    const files = p.files.filter(f => test(f.path));
    if (!files.length && !["Заметки"].includes(title)) return null;
    return h("div", { class: "grp" }, h("div", { class: "row between" }, h("span", { class: "gt" }, title),
      title === "Заметки" ? h("button", { class: "btn small ghost", onclick: () => newNote(p) }, "+ заметка") : null),
      files.map(f => h("button", { class: "file" + (f.path === ST.kfile ? " on" : ""), onclick: () => { if (guard()) { setDirty(false); ST.kfile = f.path; render(); } } },
        h("span", {}, names[f.path] || f.path.replace(/^(notes|memory|actions)\//, "")), h("span", { class: "muted" }, ago(f.mtime)))));
  }));
  const viewer = ST.kfile ? fileView("project", p.id, ST.kfile, { onSaved: () => stationGo("projects", {}) }) : h("p", { class: "muted" }, "Файлов нет.");
  return h("div", { class: "know" }, tree, h("div", { class: "viewer" }, viewer));
}
function newNote(p) {
  const name = h("input", { type: "text", placeholder: "например: idei-dlya-bloga", class: "mono" });
  modal("Новая заметка", close => [h("label", { class: "f" }, h("span", {}, "Имя файла (латиница)"), name),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: async () => {
      const n = translit(name.value) || "zametka";
      const path = `notes/${n}.md`;
      await api("/api/station/file/save", { scope: "project", id: p.id, path, text: `# ${name.value || n}\n\n`, hash: null });
      close(); ST.kfile = path; stationGo("projects", { ptab: "knowledge" });
    } }, "Создать"))]);
  setTimeout(() => name.focus(), 0);
}

function projAccess(p, g) {
  if (!g) return h("div", { class: "pad" }, h("p", { class: "muted" }, `В сейфе нет группы доступов «${p.vault_group}».`),
    h("button", { class: "btn primary", onclick: () => editGroup(null) }, "Создать группу доступов"));
  return h("div", {}, h("div", { class: "row between" }, h("p", { class: "muted" }, "Значения скрыты от нейросетей; они видят только названия."),
    h("div", { class: "row" }, h("button", { class: "btn small", onclick: () => editGroup(g) }, "Свойства группы"),
      h("button", { class: "btn small primary", onclick: () => editSecret(g, null) }, "+ Добавить доступ"))),
    g.secrets.length ? secretsTable(g) : h("p", { class: "muted" }, "Доступов пока нет."), claudeHint(g));
}

// ---------- просмотр и правка файла
function fileView(scope, id, path, opts = {}) {
  const box = h("div", { class: "fileview" }, h("p", { class: "muted" }, "Загрузка…"));
  const policy = scope === "project" && (path === "project.json" || path.startsWith("actions/"));
  const isMd = /\.md$/i.test(path);
  let cur = null;
  async function show() {
    cur = await api("/api/station/file/read", { scope, id, path });
    setDirty(false);
    const canDel = (scope === "project" && /^(notes|memory)\//.test(path)) || scope === "memory";
    let body;
    if (isMd) body = md(cur.text);
    else if (/\.json$/i.test(path)) { let t = cur.text; try { t = JSON.stringify(JSON.parse(cur.text), null, 2); } catch { } body = h("pre", { class: "code" }, t); }
    else body = h("pre", { class: "code" }, cur.text);
    box.replaceChildren(
      h("div", { class: "fhead row between" }, h("div", {}, h("span", { class: "mono" }, path), h("span", { class: "muted s" }, `  изменён ${ago(cur.mtime)}`)),
        h("div", { class: "row" }, canDel ? h("button", { class: "btn small danger", onclick: del }, "Удалить") : null,
          h("button", { class: "btn small primary", onclick: edit }, "Изменить"))),
      policy ? h("div", { class: "note warn" }, path === "project.json"
        ? "Карточка проекта: проверки, условия действий, охрана доступов. Это правила, по которым нейросети работают с проектом. Нейросеть сама их менять не может — только вы."
        : "Сценарий действия: запускается через «vault do» с доступами из сейфа. Меняйте осознанно.") : null,
      body);
  }
  function edit() {
    const ta = h("textarea", { class: "editor", spellcheck: isMd ? "true" : "false" }); ta.value = cur.text;
    const err = h("div", { class: "err" });
    const save = async () => {
      try {
        const r = await api("/api/station/file/save", { scope, id, path, text: ta.value, hash: cur.hash });
        cur.hash = r.hash; setDirty(false); toast("Сохранено"); if (opts.onSaved) opts.onSaved(); else show();
      } catch (x) { err.textContent = x.message; }
    };
    ta.addEventListener("input", () => setDirty(ta.value !== cur.text));
    ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
      if (e.key === "Tab") { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText("  ", s, ta.selectionEnd, "end"); ta.dispatchEvent(new Event("input")); }
      if (e.key === "Escape" && (!ST.dirty || confirm("Отменить изменения?"))) { setDirty(false); show(); }
    });
    box.replaceChildren(
      h("div", { class: "fhead row between" }, h("span", { class: "mono" }, path, " — правка"),
        h("div", { class: "row" }, h("span", { class: "muted s" }, "Ctrl+S — сохранить, Esc — отмена"),
          h("button", { class: "btn small", onclick: () => { if (!ST.dirty || confirm("Отменить изменения?")) { setDirty(false); show(); } } }, "Отмена"),
          h("button", { class: "btn small primary", onclick: save }, "Сохранить"))),
      err, ta);
    setTimeout(() => ta.focus(), 0);
  }
  async function del() {
    if (!confirm(`Удалить ${path}? Вернуть можно из истории git станции, если файл был закоммичен.`)) return;
    await api("/api/station/file/delete", { scope, id, path }); toast("Удалено"); if (opts.onSaved) opts.onSaved();
  }
  show().catch(e => box.replaceChildren(h("p", { class: "err" }, e.message)));
  return box;
}
function openFileModal(scope, id, path) {
  modal(path, close => [fileView(scope, id, path, {}), h("div", { class: "foot" }, h("button", { class: "btn", onclick: () => { if (guard()) { setDirty(false); close(); } } }, "Закрыть"))], "wide");
}

// ---------- запуск проверок и действий
function confirmRun(p, name) {
  const cfg = p.gates[name].cfg;
  modal(`Выполнить «${name}»?`, close => [
    h("p", {}, cfg.description || ""),
    h("p", {}, "Проект: ", h("b", {}, p.title), ", коммит ", h("span", { class: "mono" }, sha(p.git.commit)), "."),
    h("div", { class: "note warn" }, "Это настоящий запуск: он может изменить сервер клиента. Сначала можно сделать «Пробный запуск»."),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"),
      h("button", { class: "btn primary", onclick: () => { close(); runJob({ kind: "do", id: p.id, name, confirm: true }, `Запуск: ${name}`); } }, "Выполнить"))]);
}
async function runJob(body, title) {
  const r = await api("/api/station/run", body);
  const pre = h("pre", { class: "log" }, "Запускаю…");
  const status = h("div", { class: "muted" }, "Выполняется…");
  let open = true;
  modal(title, close => [status, pre, h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Закрыть"))], "wide",
    () => { open = false; if (S.tab === "projects" || S.tab === "station" || S.tab === "skills") render(); });
  (async function poll() {
    if (!open) return;
    try {
      const j = await api("/api/station/job", { job: r.job });
      pre.textContent = j.output || "…"; pre.scrollTop = pre.scrollHeight;
      if (j.done) { status.textContent = j.code === 0 ? "✓ Готово" : `✗ Завершилось с кодом ${j.code}`; status.className = j.code === 0 ? "ok" : "bad"; return; }
    } catch (e) { status.textContent = e.message; return; }
    setTimeout(poll, 700);
  })();
}
function newProject(pre = {}) {
  const title = h("input", { type: "text", value: pre.title || "", placeholder: "Например: Интернет-магазин Acme" });
  const id = h("input", { type: "text", class: "mono", value: pre.id || "", placeholder: "acme-shop" });
  let touched = !!pre.id;
  id.addEventListener("input", () => { touched = true; id.value = id.value.toLowerCase().replace(/[^a-z0-9_-]/g, "-"); });
  title.addEventListener("input", () => { if (!touched) id.value = translit(title.value); });
  const client = h("input", { type: "text", placeholder: "Кто заказчик" });
  const folder = h("input", { type: "text", class: "mono", value: pre.folder || "", placeholder: "C:\\Projects\\acme-shop" });
  modal("Новый проект", close => [
    h("p", { class: "muted" }, "Папка с кодом должна уже существовать (клон репозитория или скачанный код). В ней ничего не появится: библиотека проекта создаётся в станции, доступы — в сейфе."),
    h("label", { class: "f" }, h("span", {}, "Название"), title), h("label", { class: "f" }, h("span", {}, "Код (латиницей)"), id),
    h("label", { class: "f" }, h("span", {}, "Клиент"), client), h("label", { class: "f" }, h("span", {}, "Папка с кодом"), folder),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: async () => {
      close(); await runJob({ kind: "init", id: id.value, folder: folder.value, title: title.value, client: client.value }, "Новый проект");
      ST.pid = id.value; await reload();
    } }, "Создать"))]);
  setTimeout(() => title.focus(), 0);
}

// ---------- СКИЛЫ И АГЕНТЫ
function viewSkills() {
  return h("main", { class: "ws" }, loading(async () => {
    const ov = await loadOverview();
    const all = [...ov.skills.map(s => ({ ...s, kind: "skill" })), ...ov.agents.map(a => ({ ...a, kind: "agent" }))];
    if (!ST.sk && all.length) ST.sk = { kind: all[0].kind, id: all[0].id };
    const cur = all.find(x => ST.sk && x.kind === ST.sk.kind && x.id === ST.sk.id);
    const item = (x) => h("button", { class: "item" + (cur === x ? " on" : ""), onclick: () => stationGo("skills", { sk: { kind: x.kind, id: x.id } }) },
      h("div", { class: "row between" }, h("span", { class: "t" }, x.name), x.synced ? h("span", { class: "chip ok", title: "подключён к Claude" }, "Claude") : h("span", { class: "chip warn", title: "не подключён: «Подключить к Claude»" }, "не подкл.")),
      h("div", { class: "s clamp" }, x.description));
    const side = h("div", { class: "card side" },
      h("div", { class: "side-head" }, h("h2", {}, "Скилы"), h("button", { class: "btn small", onclick: () => newItem("skill") }, "+ Скил")),
      h("p", { class: "muted small pad-s" }, "«Как делать»: порядок действий, проверки, шаблоны. Нейросеть подгружает скил, когда задача подходит под его описание."),
      h("div", { class: "list" }, ov.skills.length ? ov.skills.map(s => item(all.find(x => x.kind === "skill" && x.id === s.id))) : h("div", { class: "empty" }, "Скилов нет.")),
      h("div", { class: "side-head" }, h("h2", {}, "Агенты"), h("button", { class: "btn small", onclick: () => newItem("agent") }, "+ Агент")),
      h("p", { class: "muted small pad-s" }, "Роли: кто и зачем выполняет задачу (проверяющий, автор статей…). Им оркестратор раздаёт задачи."),
      h("div", { class: "list" }, ov.agents.length ? ov.agents.map(a => item(all.find(x => x.kind === "agent" && x.id === a.id))) : h("div", { class: "empty" }, "Агентов пока нет.")),
      h("div", { class: "pad-s" }, h("button", { class: "btn", style: "width:100%", onclick: () => runJob({ kind: "sync" }, "Подключение к Claude") }, "Подключить всё к Claude")));
    let detail;
    if (!cur) detail = h("div", { class: "card detail" }, h("p", { class: "muted" }, "Выберите скил или агента."));
    else {
      const files = cur.kind === "skill" ? cur.files : [cur.id];
      const fpath = cur.kind === "skill" ? (ST.skfile && files.includes(ST.skfile) ? ST.skfile : "SKILL.md") : cur.id;
      detail = h("div", { class: "card detail" },
        h("div", { class: "row between" }, h("div", {}, h("h1", {}, cur.name), h("div", { class: "row" }, h("span", { class: "chip" }, cur.kind === "skill" ? "скил" : "агент"),
          cur.synced ? h("span", { class: "chip ok" }, "подключён к Claude") : h("span", { class: "chip warn" }, "не подключён к Claude"),
          h("span", { class: "muted s" }, `изменён ${ago(cur.mtime)}`)))),
        h("div", { class: "note" }, h("b", {}, "Когда применяется: "), cur.description || "—"),
        cur.kind === "skill" && files.length > 1 ? h("nav", { class: "subtabs" }, files.map(f => h("button", { class: f === fpath ? "on" : "", onclick: () => stationGo("skills", { sk: ST.sk, skfile: f }) }, f))) : null,
        fileView(cur.kind, cur.kind === "skill" ? cur.id : "", fpath, { onSaved: () => stationGo("skills", {}) }),
        h("p", { class: "muted s mt" }, "Файл: ", h("span", { class: "mono" }, cur.path), cur.synced ? "" : " · чтобы Claude увидел изменения, нажмите «Подключить всё к Claude»."));
    }
    return [side, detail];
  }));
}
function newItem(kind) {
  const name = h("input", { type: "text", class: "mono", placeholder: kind === "skill" ? "client-report" : "reviewer" });
  name.addEventListener("input", () => { name.value = name.value.toLowerCase().replace(/[^a-z0-9_-]/g, "-"); });
  const desc = h("textarea", { style: "min-height:70px;font-family:inherit;font-size:14px",
    placeholder: kind === "skill" ? "Когда применять: «Еженедельный отчёт клиенту… Используй, когда пользователь просит отчёт для клиента»" : "Кто это и для каких задач: «Проверяет изменения: тесты, дифф, прод…»" });
  const err = h("div", { class: "err" });
  modal(kind === "skill" ? "Новый скил" : "Новый агент", close => [
    h("label", { class: "f" }, h("span", {}, "Имя (латиница)"), name),
    h("label", { class: "f" }, h("span", {}, "Описание — по нему нейросеть решает, когда это применять"), desc), err,
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: async () => {
      try { const r = await api("/api/station/new", { kind, name: name.value, description: desc.value }); close();
        stationGo("skills", { sk: { kind, id: kind === "skill" ? r.id : r.path } }); toast("Создано из шаблона — допишите инструкцию"); }
      catch (x) { err.textContent = x.message; }
    } }, "Создать"))]);
  setTimeout(() => name.focus(), 0);
}

// ---------- поиск
function openSearch() {
  const q = h("input", { type: "text", placeholder: "Что ищем: слово из заметки, журнала, скила, правила…" });
  const res = h("div", { class: "results" }, h("p", { class: "muted" }, "Ищет по библиотекам всех проектов, скилам, агентам, документам и памяти станции."));
  let t;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(go, 250); });
  async function go() {
    if (q.value.trim().length < 2) return;
    const r = await api("/api/station/search", { q: q.value });
    if (!r.results.length) return res.replaceChildren(h("p", { class: "muted" }, "Ничего не найдено."));
    res.replaceChildren(...r.results.map(x => h("button", { class: "hit", onclick: () => openHit(x) },
      h("div", { class: "row" }, h("span", { class: "chip" }, { project: "проект " + x.id, skill: "скил " + x.id, agent: "агент", doc: "документ", memory: "память" }[x.scope]),
        h("span", { class: "mono s" }, `${x.path}:${x.line}`)),
      h("div", { class: "s" }, x.snippet))));
  }
  let closeFn;
  function openHit(x) {
    if (!guard()) return;
    closeFn();
    if (x.scope === "project") stationGo("projects", { pid: x.id, ptab: x.path === "journal.md" ? "journal" : "knowledge", kfile: x.path });
    else if (x.scope === "skill") stationGo("skills", { sk: { kind: "skill", id: x.id }, skfile: x.path });
    else if (x.scope === "agent") stationGo("skills", { sk: { kind: "agent", id: x.path } });
    else openFileModal(x.scope, "", x.path);
  }
  modal("Поиск по станции", close => { closeFn = close; return [q, res]; }, "wide");
  setTimeout(() => q.focus(), 0);
}
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && S.state && S.state.authed) { e.preventDefault(); openSearch(); }
});
// Нейросети меняют файлы, пока вы смотрите: при возвращении на вкладку — свежие данные (если нет несохранённых правок)
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !ST.dirty && S.state && S.state.authed && ["station", "projects", "skills"].includes(S.tab)
    && !document.getElementById("modal-root").children.length) render();
});
