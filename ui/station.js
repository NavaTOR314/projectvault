"use strict";
// База в интерфейсе: ядро (инструкции оркестраторов), проекты (обзор, журнал, знания, доступы), скилы и агенты, поиск, запуск проверок.
// Данные кэшируются: переключения мгновенные, свежие данные подтягиваются в фоне и перерисовывают только своё место.
// Весь текст — через textContent / h(); Markdown собирается в DOM без innerHTML.

const ST = { pid: null, ptab: "overview", kfile: null, pq: "", pfilter: "active", ctab: "docs", cfile: null,
  skind: "skill", sk: null, skfile: null, sq: "", dirty: false, editing: false };
const CACHE = new Map();   // ключ → { data, s (JSON), at }
const FRESH_MS = 4000;     // моложе — не перезапрашиваем

// ---------- мелочи
function ago(ts) {
  if (!ts) return "—";
  const d = new Date(String(ts).replace(" ", "T")); const s = (Date.now() - d) / 1000;
  if (isNaN(s)) return ts;
  if (s < 60) return "только что";
  if (s < 3600) return `${Math.round(s / 60)} мин назад`;
  if (s < 86400) return `${Math.round(s / 3600)} ч назад`;
  if (s < 172800) return "вчера";
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
}
const sha = (c) => (c ? c.slice(0, 7) : "—");
function guard() { return !ST.dirty || confirm("Есть несохранённые изменения. Уйти без сохранения?"); }
function setDirty(v) { ST.dirty = v; }
window.addEventListener("beforeunload", (e) => { if (ST.dirty) { e.preventDefault(); e.returnValue = ""; } });
function copyText(t) { navigator.clipboard.writeText(t).then(() => toast("Скопировано")); }

// ---------- кэш: показать сразу, обновить в фоне
const PENDING = new Map();  // ключ → один общий запрос, сколько бы блоков его ни ждали
const GEN = new Map();      // ключ → номер правки: ответ, запрошенный до правки, её не затирает
function fetchShared(key, fetcher) {
  if (!PENDING.has(key)) {
    const gen = GEN.get(key) || 0;
    const pr = fetcher().then(data => {
      if ((GEN.get(key) || 0) !== gen) return { data, changed: false };
      const s = JSON.stringify(data); const old = CACHE.get(key);
      CACHE.set(key, { data, s, at: Date.now() });
      return { data, changed: !old || old.s !== s };
    }).finally(() => { if (PENDING.get(key) === pr) PENDING.delete(key); });
    PENDING.set(key, pr);
  }
  return PENDING.get(key);
}
// Поправить данные в кэше сразу после своей правки (без ожидания свежей сводки); свежие данные подтянутся следом
function patchCache(key, fn) {
  GEN.set(key, (GEN.get(key) || 0) + 1); PENDING.delete(key);
  const hit = CACHE.get(key);
  if (hit) { fn(hit.data); hit.s = JSON.stringify(hit.data); hit.at = 0; }
}
function cached(key, fetcher, build, opts = {}) {
  const box = h("div", { class: opts.cls || "cbox" });
  let shown = null;  // JSON того, что сейчас нарисовано в этом блоке
  const draw = (data, s) => { shown = s; box.replaceChildren(...[].concat(build(data)).filter(x => x != null && x !== false)); };
  const hit = CACHE.get(key);
  if (hit) draw(hit.data, hit.s); else box.append(h("div", { class: "skeleton" }));
  if (!hit || Date.now() - hit.at > FRESH_MS) {
    fetchShared(key, fetcher).then(() => {
      const cur = CACHE.get(key);
      if (cur && cur.s !== shown && box.isConnected && !ST.editing) draw(cur.data, cur.s);
    }).catch(e => { if (!hit) box.replaceChildren(h("p", { class: "err pad" }, e.message)); });
  }
  return box;
}
function invalidate(prefix) { for (const k of [...CACHE.keys()]) if (k.startsWith(prefix)) CACHE.get(k).at = 0; }
const getOverview = () => api("/api/station/overview", {});
const getProject = (id) => api("/api/station/project", { id });
const getCore = () => api("/api/station/core", {});

// Перерисовка с сохранением прокрутки, если остаёмся на том же месте
let lastPlace = "";
function stationGo(tab, opts = {}) {
  if (!guard()) return;
  setDirty(false); ST.editing = false;
  S.tab = tab;
  for (const k of ["pid", "ptab", "kfile", "skind", "sk", "skfile", "ctab", "cfile"]) if (opts[k] !== undefined) ST[k] = opts[k];
  render();
}
function placeKey() { return [S.tab, ST.pid, ST.ptab, ST.kfile, ST.skind, ST.sk, ST.skfile, ST.ctab, ST.cfile].join("|"); }
function keepScroll(fn) {
  const key = placeKey(); const y = window.scrollY; const sideEl = document.querySelector(".side");
  const sy = sideEl ? sideEl.scrollTop : 0;
  fn();
  if (key === lastPlace) { window.scrollTo(0, y); const s2 = document.querySelector(".side"); if (s2) s2.scrollTop = sy; }
  else window.scrollTo(0, 0);
  lastPlace = key;
}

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
      const body = rows.filter(r => !(/^[\s|:-]+$/.test(r) && r.includes("-")));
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

// ---------- значки состояния
function gitBadge(p) {
  if (!p.git || !p.git.git) return h("span", { class: "muted" }, "нет git");
  return h("span", { class: "mono" }, sha(p.git.commit), " ", p.git.clean ? h("span", { class: "muted" }, "· всё закоммичено")
    : h("span", { class: "chip warn", title: (p.git.dirty || []).join("\n") }, "есть незакоммиченные изменения"));
}

// ---------- ПРОЕКТЫ
function viewProjects() {
  const side = h("div", { class: "card side" },
    h("div", { class: "side-head" }, h("h2", {}, "Проекты"), h("button", { class: "btn small", onclick: (e) => popMenu(e.currentTarget, [
      { text: "Проект", run: () => newProject() }, { text: "Группа", run: () => newGroup() }]) }, "+ Новый")),
    cached("overview", getOverview, (ov) => projectList(ov)));
  let detail;
  if (ST.pid) detail = cached("project:" + ST.pid, () => getProject(ST.pid), projectDetail, { cls: "card detail" });
  else detail = cached("overview", getOverview, (ov) => {
    const first = ov.projects.find(p => p.status === "active") || ov.projects[0];
    if (first) { setTimeout(() => stationGo("projects", { pid: first.id }), 0); return h("div"); }
    return h("div", { class: "empty-state" }, h("h2", {}, "Проектов пока нет"),
      h("p", { class: "muted" }, "Проект — это папка с кодом клиента. Библиотека знаний и доступы появятся в Базе, в папке ничего не изменится."),
      h("button", { class: "btn primary", onclick: () => newProject() }, "+ Новый проект"));
  }, { cls: "card detail" });
  return h("main", { class: "ws" }, side, detail);
}

function projectList(ov) {
  const list = [...ov.projects].sort((a, b) => a.title.localeCompare(b.title, "ru"));
  const groups = ov.project_groups || [];
  const box = h("div", { class: "list" });
  const fill = () => {
    const q = ST.pq.toLowerCase();
    const fits = (p) => (ST.pfilter === "all" || p.status === ST.pfilter) && (!q || (p.title + " " + p.id + " " + p.client).toLowerCase().includes(q));
    const inGroup = new Set(groups.flatMap(g => g.projects));
    const item = (p) => projectItem(p, ov, box);
    const loose = h("div", { class: "loose" }, list.filter(p => !inGroup.has(p.id) && fits(p)).map(item));
    if (groups.length) dropTarget(loose, "");
    const blocks = groups.map(g => {
      const all = list.filter(p => g.projects.includes(p.id)); const shown = all.filter(fits);
      if (!shown.length && (all.length || q)) return null;  // при поиске и фильтре — только группы с найденным
      return groupBlock(g, shown.map(item), !!q);
    }).filter(Boolean);
    box.replaceChildren(...(loose.children.length || blocks.length ? [loose, ...blocks]
      : [h("div", { class: "empty" }, list.length ? "Ничего не найдено" : "Пусто")]));
  };
  fill();
  const counts = { active: 0, paused: 0, closed: 0 }; list.forEach(p => { counts[p.status] = (counts[p.status] || 0) + 1; });
  const filters = [["active", "Активные"], ["paused", "Пауза"], ["closed", "Закрытые"], ["all", "Все"]]
    .filter(([k]) => k === "active" || k === "all" || counts[k]);
  const chips = filters.length > 2 ? h("div", { class: "chips" }, filters.map(([k, l]) =>
    h("button", { class: "chip" + (ST.pfilter === k ? " on" : ""), onclick: (e) => { ST.pfilter = k; e.target.parentNode.querySelectorAll(".chip").forEach(c => c.classList.toggle("on", c === e.target)); fill(); } }, l))) : null;
  const search = list.length > 7 ? h("input", { type: "text", placeholder: "Найти проект", value: ST.pq, oninput: (e) => { ST.pq = e.target.value; fill(); } }) : null;
  return [search || chips ? h("div", { class: "pad-s" }, search, chips) : null, box];
}

// ---------- группы проектов: как папки в боковой панели Claude — свернуть, переименовать, перетащить проект
const DRAG_TYPE = "text/x-pv-project";
const SHUT_KEY = "pv.groups.collapsed";  // свёрнутые группы — только в этом браузере, в файлы не пишем
function shutGroups() { try { return new Set(JSON.parse(localStorage.getItem(SHUT_KEY) || "[]")); } catch { return new Set(); } }
function setShut(name, on) { const s = shutGroups(); if (on) s.add(name); else s.delete(name); localStorage.setItem(SHUT_KEY, JSON.stringify([...s])); }

function projectItem(p, ov, listBox) {
  const canDrag = (ov.project_groups || []).length > 0;
  const wrap = h("div", { class: "iwrap", draggable: canDrag ? "true" : null,
    oncontextmenu: (e) => { e.preventDefault(); projectMenu(p, ov, wrap, pointAt(e)); } });
  if (canDrag) {
    wrap.addEventListener("dragstart", (e) => { e.dataTransfer.setData(DRAG_TYPE, p.id); e.dataTransfer.effectAllowed = "move"; listBox.classList.add("dragging"); });
    wrap.addEventListener("dragend", () => listBox.classList.remove("dragging"));
  }
  const more = h("button", { class: "more", title: "Переименовать, перенести в группу", "aria-label": "Действия с проектом",
    onclick: (e) => { e.stopPropagation(); projectMenu(p, ov, wrap, more); } }, "⋯");
  wrap.append(h("button", { class: "item" + (p.id === ST.pid ? " on" : ""), title: p.client || "",
    onclick: () => { if (p.id !== ST.pid) stationGo("projects", { pid: p.id, kfile: null }); } },
    h("span", { class: "t" }, p.title), p.lock ? h("span", { class: "dot", title: "в работе: " + p.lock.by }) : null), more);
  return wrap;
}
function projectMenu(p, ov, wrap, anchor) {
  const groups = ov.project_groups || [];
  const cur = groups.find(g => g.projects.includes(p.id));
  popMenu(anchor, [
    { text: "Переименовать", run: () => renameProject(p, wrap) },
    "-", { label: "Группа" },
    ...groups.map(g => ({ text: g.name, on: g === cur, run: () => moveProject(p.id, g.name) })),
    cur ? { text: "Без группы", on: false, run: () => moveProject(p.id, "") } : null,
    { text: "Новая группа…", on: false, run: () => newGroup(p.id) },
  ]);
}
function groupBlock(g, items, searching) {
  const shut = !searching && shutGroups().has(g.name);
  const block = h("div", { class: "pgroup" + (shut ? " shut" : "") });
  const toggle = () => { const s = !block.classList.contains("shut"); block.classList.toggle("shut", s); setShut(g.name, s); head.setAttribute("aria-expanded", String(!s)); };
  const more = h("button", { class: "more", title: "Переименовать, удалить", "aria-label": "Действия с группой",
    onclick: (e) => { e.stopPropagation(); groupMenu(g, head, more); } }, "⋯");
  const head = h("div", { class: "ghead" + (g.projects.includes(ST.pid) ? " has-on" : ""), role: "button", tabindex: "0", "aria-expanded": String(!shut),
    onclick: toggle, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } },
    oncontextmenu: (e) => { e.preventDefault(); groupMenu(g, head, pointAt(e)); } },
    h("span", { class: "gname" }, g.name), h("span", { class: "chev" }), more);
  block.append(head, h("div", { class: "gbody" }, items.length ? items : h("div", { class: "gempty" }, "Пусто — перетащите сюда проект")));
  dropTarget(block, g.name);
  return block;
}
function groupMenu(g, head, anchor) {
  popMenu(anchor, [
    { text: "Переименовать", run: () => inlineEdit(head, g.name, (name) => {
      const shut = shutGroups().has(g.name);  // свёрнутость переходит к новому названию
      return groupsOp({ op: "rename", name: g.name, new: name }, () => { setShut(g.name, false); if (shut) setShut(name, true); });
    }) },
    { text: "Удалить группу", danger: true, run: () => {
      if (g.projects.length && !confirm(`Удалить группу «${g.name}»? Проекты останутся — просто без группы.`)) return;
      setShut(g.name, false); groupsOp({ op: "delete", name: g.name });
    } },
  ]);
}
function dropTarget(el, name) {
  el.addEventListener("dragover", (e) => { if (!e.dataTransfer.types.includes(DRAG_TYPE)) return; e.preventDefault(); e.dataTransfer.dropEffect = "move"; el.classList.add("drop"); });
  el.addEventListener("dragleave", (e) => { if (!el.contains(e.relatedTarget)) el.classList.remove("drop"); });
  el.addEventListener("drop", (e) => { e.preventDefault(); el.classList.remove("drop"); const id = e.dataTransfer.getData(DRAG_TYPE); if (id) moveProject(id, name); });
}
async function groupsOp(body, done) {
  const r = await api("/api/station/groups", body);
  if (done) done();
  patchCache("overview", (d) => { d.project_groups = r.groups; });
  render();
}
function moveProject(id, name) {
  const ov = (CACHE.get("overview") || {}).data;
  const cur = ov && (ov.project_groups || []).find(g => g.projects.includes(id));
  if ((cur ? cur.name : "") === name) return;
  if (name) setShut(name, false);  // перенесённый проект должен остаться на виду
  return groupsOp({ op: "move", id, name });
}
function newGroup(pid) {
  const name = h("input", { type: "text", placeholder: "Например: Подработки" });
  const err = h("div", { class: "err" });
  let closeFn;
  const create = async () => {
    try { await groupsOp(pid ? { op: "move", id: pid, name: name.value } : { op: "create", name: name.value }); closeFn(); }
    catch (x) { err.textContent = x.message; }
  };
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") create(); });
  modal("Новая группа", close => { closeFn = close; return [h("label", { class: "f" }, h("span", {}, "Название"), name), err,
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: create }, "Создать"))]; });
  setTimeout(() => name.focus(), 0);
}
function renameProject(p, target) {
  inlineEdit(target, p.title, async (title) => {
    const r = await api("/api/station/project/rename", { id: p.id, title });
    patchCache("overview", (d) => { const x = d.projects.find(q => q.id === p.id); if (x) x.title = r.title; });
    patchCache("project:" + p.id, (d) => { d.title = r.title; if (d.card) d.card.title = r.title; });
    CACHE.delete(`file:project:${p.id}:project.json`);  // карточка изменилась — открыть её заново, без конфликта правки
    render();
  });
}

// Поле ввода на месте текста: Enter или уход фокуса — сохранить, Esc — отменить
function inlineEdit(target, value, onSave) {
  if (target.querySelector("input.inline-edit")) return;
  const before = [...target.childNodes]; const drag = target.getAttribute("draggable");
  const inp = h("input", { type: "text", class: "inline-edit", value, spellcheck: "false" });
  let done = false;
  const finish = async (save) => {
    if (done) return; done = true; ST.editing = false;
    const v = inp.value.replace(/\s+/g, " ").trim();
    if (save && v && v !== value) { try { await onSave(v); return; } catch (x) { toast(x.message); } }
    target.replaceChildren(...before); if (drag) target.setAttribute("draggable", drag);
  };
  inp.addEventListener("keydown", (e) => {
    e.stopPropagation();  // пробел и Enter не должны сворачивать группу или открывать поиск
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  for (const ev of ["click", "mousedown", "dblclick"]) inp.addEventListener(ev, (e) => e.stopPropagation());
  inp.addEventListener("blur", () => finish(true));
  ST.editing = true; target.removeAttribute("draggable");
  target.replaceChildren(inp); inp.focus(); inp.select();
}

// Всплывающее меню у кнопки «⋯» или под курсором (правый щелчок)
let closeMenu = null, shutBy = null;
function pointAt(e) { return { x: e.clientX, y: e.clientY }; }
function popMenu(anchor, items) {
  if (closeMenu) closeMenu();
  if (shutBy && shutBy.el === anchor && Date.now() - shutBy.at < 400) return;  // повторный щелчок по «⋯» — закрыть, а не открыть снова
  const isEl = anchor instanceof Element;
  const r = isEl ? anchor.getBoundingClientRect() : { left: anchor.x, right: anchor.x, top: anchor.y, bottom: anchor.y };
  const el = h("div", { class: "pmenu", role: "menu" }, items.filter(Boolean).map(it => it === "-" ? h("div", { class: "sep" })
    : it.label ? h("div", { class: "mlabel" }, it.label)
    : h("button", { role: "menuitem", class: it.danger ? "danger" : null, onclick: () => { close(); it.run(); } },
      "on" in it ? h("span", { class: "ck" }, it.on ? "✓" : "") : null, it.text)));
  document.body.append(el);
  el.style.left = Math.max(8, Math.min(r.left, innerWidth - el.offsetWidth - 8)) + "px";
  el.style.top = (r.bottom + 4 + el.offsetHeight > innerHeight - 8 ? Math.max(8, r.top - el.offsetHeight - 4) : r.bottom + 4) + "px";
  if (isEl) anchor.classList.add("open");
  const away = (e) => { if (!el.contains(e.target)) { if (isEl && anchor.contains(e.target)) shutBy = { el: anchor, at: Date.now() }; close(); } };
  const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  function close() {
    el.remove(); if (isEl) anchor.classList.remove("open"); closeMenu = null;
    document.removeEventListener("mousedown", away, true); document.removeEventListener("keydown", key, true);
    document.removeEventListener("scroll", close, true); window.removeEventListener("blur", close); window.removeEventListener("resize", close);
  }
  document.addEventListener("mousedown", away, true); document.addEventListener("keydown", key, true);
  document.addEventListener("scroll", close, true); window.addEventListener("blur", close); window.addEventListener("resize", close);
  closeMenu = close;
}

function projectDetail(p) {
  setTimeout(() => prefetchFiles(p), 300);
  const g = S.groups.find(x => x.name === p.vault_group);
  const tabs = [["overview", "Обзор"], ["journal", "Журнал"], ["knowledge", "Знания"], ["access", "Доступы"]];
  const body = ST.ptab === "journal" ? projJournal(p) : ST.ptab === "knowledge" ? projKnowledge(p)
    : ST.ptab === "access" ? projAccess(p, g) : projOverview(p);
  return [
    h("div", { class: "phead" },
      h("div", {}, h("h1", { class: "editable", onclick: (e) => renameProject(p, e.currentTarget) }, p.title),
        h("div", { class: "row muted s" }, p.client || null, statusBadge(p.status))),
      h("div", { class: "row muted s" }, p.folder ? h("button", { class: "btn small ghost mono", title: "Скопировать путь", onclick: () => copyText(p.folder) }, p.folder) : null,
        p.repo ? h("a", { href: p.repo, target: "_blank", rel: "noopener noreferrer" }, "репозиторий ↗") : null)),
    h("nav", { class: "subtabs" }, tabs.map(([k, l]) => h("button", { class: ST.ptab === k ? "on" : "", onclick: () => { if (ST.ptab !== k) stationGo("projects", { ptab: k }); } },
      l, k === "journal" && p.journal.length ? h("span", { class: "cnt" }, p.journal.length) : null,
      k === "access" && g ? h("span", { class: "cnt" }, g.secrets.length) : null))),
    body,
  ];
}

function projOverview(p) {
  const card = (title, ...kids) => h("section", { class: "card pad" }, h("h3", {}, title), ...kids);
  const checks = card("Проверки",
    p.checks.length ? p.checks.map(c => h("div", { class: "line row between" },
      h("div", {}, h("b", {}, c.name), h("div", { class: "mono s muted" }, c.cmd)),
      c.ok ? h("span", { class: "ok s" }, `✓ пройдена для ${sha(p.git.commit)}`) : h("span", { class: "bad s" }, c.stamp_commit ? `✗ последний раз — для ${sha(c.stamp_commit)}` : "✗ не запускалась")))
      : h("p", { class: "muted" }, "Проверок нет. Их задают в карточке проекта (Знания → Карточка)."),
    p.checks.length ? h("button", { class: "btn", onclick: () => runJob({ kind: "check", id: p.id }, "Проверки") }, "Запустить проверки") : null);
  const actions = card("Действия",
    Object.keys(p.gates).length ? Object.entries(p.gates).map(([name, gt]) => {
      const cfg = gt.cfg; const cond = [];
      if (cfg.requires) cond.push("проверки " + cfg.requires.join(", "));
      if (cfg.clean) cond.push("всё закоммичено");
      if (cfg.hours) cond.push("время " + cfg.hours);
      if (cfg.days) cond.push("дни " + cfg.days.join(", "));
      return h("div", { class: "line" },
        h("div", { class: "row between" }, h("b", {}, name), gt.last ? h("span", { class: "muted s" }, `${ago(gt.last.at)} · ${sha(gt.last.commit)}`) : null),
        cfg.description ? h("div", { class: "s" }, cfg.description) : null,
        cond.length ? h("div", { class: "muted s" }, "Нужно: " + cond.join(" · ")) : null,
        gt.fails.length ? h("ul", { class: "fails" }, gt.fails.map(f => h("li", {}, f))) : null,
        h("div", { class: "row mt-s" },
          h("button", { class: "btn small", onclick: () => runJob({ kind: "do", id: p.id, name, dry: true }, `Пробный запуск: ${name}`) }, "Пробный запуск"),
          h("button", { class: "btn small primary", disabled: gt.fails.length ? true : null, title: gt.fails.length ? "Сначала выполните условия" : null, onclick: () => confirmRun(p, name) }, "Выполнить…")));
    }) : h("p", { class: "muted" }, "Действий нет."));
  const hasStatus = p.files.some(f => f.path === "status.md");
  const now = card("Сейчас", hasStatus
    ? fileView("project", p.id, "status.md", { noTitle: true, onSaved: () => invalidate("project:" + p.id) })
    : [h("p", { class: "muted" }, "Где остановились и что дальше. Нейросеть переписывает это в конце работы, можно и вручную."),
      h("button", { class: "btn small", onclick: async () => {
        await api("/api/station/file/save", { scope: "project", id: p.id, path: "status.md", text: STATUS_TPL, hash: null });
        invalidate("project:" + p.id); render();
      } }, "Заполнить")]);
  const state = card("Состояние",
    h("div", { class: "line" }, gitBadge(p)),
    p.lock ? h("div", { class: "line row between" }, h("span", {}, h("span", { class: "chip info" }, "в работе"), ` ${p.lock.by}`, p.lock.task ? ` — ${p.lock.task}` : "", h("span", { class: "muted s" }, ` · ${ago(p.lock.at)}`)),
      h("button", { class: "btn small", onclick: async () => { if (!confirm(`Снять занятость «${p.lock.by}»? Только если исполнитель точно закончил.`)) return; await api("/api/station/release", { id: p.id }); invalidate("project:" + p.id); invalidate("overview"); render(); } }, "Освободить"))
      : h("div", { class: "line muted s" }, "Никто не работает над проектом"));
  const next = p.next.length && !hasStatus ? card("Дальше", h("ul", { class: "plain" }, p.next.map(x => h("li", {}, mdInline(x))))) : null;
  const recent = p.journal.length ? card("Последнее в журнале", p.journal.slice(0, 2).map(entryView),
    h("button", { class: "btn small ghost", onclick: () => stationGo("projects", { ptab: "journal" }) }, "Весь журнал →")) : null;
  return h("div", { class: "cards" }, h("div", {}, now, state, next, recent), h("div", {}, checks, actions));
}
// Пустое «Сейчас» — то же, что STATUS_TPL в station.py
const STATUS_TPL = "# Сейчас\n\n**Цель:** \n\n**Где остановились:** \n\n**Дальше:**\n- \n\n**Открытые вопросы:**\n- \n";

function entryView(e) {
  return h("article", { class: "entry" }, h("div", { class: "row s" }, h("b", {}, e.at), h("span", { class: "chip" + (e.by === "я" ? " info" : "") }, e.by || "—")), md(e.text));
}

function projJournal(p, key = "project:" + p.id) {
  const ta = h("textarea", { placeholder: "Новая запись: что сделано, что решили, что дальше…", oninput: (e) => setDirty(!!e.target.value.trim()) });
  const authors = [...new Set(p.journal.map(e => e.by).filter(Boolean))];
  let who = "";
  const listEl = h("div", { class: "card pad" });
  const fillList = () => listEl.replaceChildren(...(p.journal.length ? p.journal.filter(e => !who || e.by === who).map(entryView) : [h("p", { class: "muted" }, "Записей пока нет")]));
  fillList();
  const save = async () => {
    if (!ta.value.trim()) return;
    await api("/api/station/journal/add", { id: p.id, text: ta.value }); setDirty(false);
    invalidate(key); invalidate("overview"); toast("Записано"); render();
  };
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.ctrlKey) save(); });
  return h("div", { class: "stack" },
    h("div", { class: "card pad compose" }, ta, h("div", { class: "row between" }, h("span", { class: "muted s" }, "Ctrl+Enter — записать"),
      h("button", { class: "btn primary", onclick: save }, "Записать"))),
    authors.length > 1 ? h("div", { class: "row" }, h("span", { class: "muted s" }, "Автор:"),
      h("select", { class: "inline", onchange: (e) => { who = e.target.value; fillList(); } }, h("option", { value: "" }, "все"), authors.map(a => h("option", { value: a }, a)))) : null,
    listEl);
}

const KNOW_GROUPS = [
  ["О проекте", f => ["status.md", "README.md", "rules.md"].includes(f), { "status.md": "Сейчас", "README.md": "Описание", "rules.md": "Правила" }],
  ["Заметки", f => f.startsWith("notes/"), {}],
  ["Память Claude", f => f.startsWith("memory/"), { "memory/MEMORY.md": "Оглавление памяти" }],
  ["Настройки проекта", f => f === "project.json" || f.startsWith("actions/") || f === "journal.md",
    { "project.json": "Карточка: проверки, действия", "journal.md": "Журнал (файл)" }],
];
const prettyName = (f) => /\.md$/i.test(f) ? f.replace(/^.*\//, "").replace(/\.md$/i, "").replace(/[-_]/g, " ") : f.replace(/^.*\//, "");
// Заметки проекта подгружаем заранее — открываются мгновенно
function prefetchFiles(p) {
  for (const f of p.files) if (/\.md$/i.test(f.path) && f.size < 60000 && f.path !== "journal.md") {
    const key = `file:project:${p.id}:${f.path}`;
    if (!CACHE.has(key)) fetchShared(key, () => api("/api/station/file/read", { scope: "project", id: p.id, path: f.path })).catch(() => {});
  }
}
function projKnowledge(p) {
  // выбор не затираем: в кэше может ещё не быть только что созданной заметки — свежие данные придут следом
  const kf = ST.kfile && p.files.some(f => f.path === ST.kfile) ? ST.kfile : p.files.some(f => f.path === "README.md") ? "README.md" : (p.files[0] || {}).path;
  const tree = h("nav", { class: "tree" }, KNOW_GROUPS.map(([title, test, names]) => {
    const files = p.files.filter(f => test(f.path));
    if (!files.length && title !== "Заметки") return null;
    return h("div", { class: "grp" }, h("div", { class: "row between" }, h("span", { class: "gt" }, title),
      title === "Заметки" ? h("button", { class: "btn small ghost", title: "Новая заметка", onclick: () => newNote("project", p.id, "notes/",
        (path) => { invalidate("project:" + p.id); stationGo("projects", { ptab: "knowledge", kfile: path }); }) }, "+") : null),
      files.map(f => h("button", { class: "file" + (f.path === kf ? " on" : ""), title: f.path, onclick: () => { if (f.path !== kf) stationGo("projects", { kfile: f.path }); } },
        h("span", {}, names[f.path] || f.title || prettyName(f.path)))));
  }));
  return h("div", { class: "know" }, tree, h("div", { class: "card pad viewer" }, kf ? fileView("project", p.id, kf, {
    onSaved: () => { invalidate("project:" + p.id); invalidate("overview"); } }) : h("p", { class: "muted" }, "Файлов нет")));
}
function newNote(scope, id, dir, go) {
  const name = h("input", { type: "text", placeholder: "Например: Идеи для блога" });
  modal("Новая заметка", close => [h("label", { class: "f" }, h("span", {}, "Название"), name),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: async () => {
      const n = translit(name.value) || "zametka"; const path = `${dir}${n}.md`;
      await api("/api/station/file/save", { scope, id, path, text: `# ${name.value || n}\n\n`, hash: null });
      close(); go(path);
    } }, "Создать"))]);
  setTimeout(() => name.focus(), 0);
}

function projAccess(p, g) {
  if (!g) return h("div", { class: "card pad" }, h("p", { class: "muted" }, `В сейфе ещё нет доступов этого проекта.`),
    h("button", { class: "btn primary", onclick: () => editGroup(null) }, "Создать группу доступов"));
  return h("div", { class: "card pad" }, h("div", { class: "row between" }, h("p", { class: "muted s" }, "Значения скрыты от нейросетей — они видят только названия."),
    h("div", { class: "row" }, h("button", { class: "btn small", onclick: () => editGroup(g) }, "Свойства"),
      h("button", { class: "btn small primary", onclick: () => editSecret(g, null) }, "+ Добавить доступ"))),
    g.secrets.length ? secretsTable(g) : h("p", { class: "muted" }, "Доступов пока нет."), claudeHint(g));
}

// ---------- просмотр и правка файла
function fileView(scope, id, path, opts = {}) {
  const key = `file:${scope}:${id}:${path}`;
  const policy = scope === "project" && (path === "project.json" || path.startsWith("actions/"));
  const isMd = /\.md$/i.test(path);
  const box = h("div", { class: "fileview" });
  let cur = null;
  const show = (data) => {
    cur = data; ST.editing = false;
    const canDel = (scope === "project" && /^(notes|memory)\//.test(path)) || (scope === "core" && /^core\/(notes|memory)\//.test(path));
    let body;
    if (isMd) body = md(opts.noTitle ? cur.text.replace(/^\s*#\s+[^\n]*\n+/, "") : cur.text);  // заголовок уже есть у карточки
    else if (/\.json$/i.test(path)) { let t = cur.text; try { t = JSON.stringify(JSON.parse(cur.text), null, 2); } catch { } body = h("pre", { class: "code" }, t); }
    else body = h("pre", { class: "code" }, cur.text);
    box.replaceChildren(...[  // replaceChildren(null) печатает «null» — пустые части убираем
      h("div", { class: "fhead row between" }, h("span", { class: "muted s" }, `изменён ${ago(cur.mtime)}`),
        h("div", { class: "row" }, canDel ? h("button", { class: "btn small ghost danger", onclick: del }, "Удалить") : null,
          h("button", { class: "btn small", onclick: edit }, "Изменить"))),
      policy ? h("div", { class: "note warn" }, path === "project.json"
        ? "Правила работы с проектом: проверки, условия выкладки, охрана доступов. Нейросеть сама их не меняет — только вы."
        : "Сценарий действия: запускается через «vault do» с доступами из сейфа. Меняйте осознанно.") : null,
      opts.hint ? h("div", { class: "note" }, opts.hint) : null,
      body].filter(Boolean));
  };
  function edit() {
    ST.editing = true;
    const ta = h("textarea", { class: "editor", spellcheck: isMd ? "true" : "false" }); ta.value = cur.text;
    const err = h("div", { class: "err" });
    const cancel = () => { if (!ST.dirty || confirm("Отменить изменения?")) { setDirty(false); show(cur); } };
    const save = async () => {
      try {
        const r = await api("/api/station/file/save", { scope, id, path, text: ta.value, hash: cur.hash });
        const data = { ...cur, text: ta.value, hash: r.hash, mtime: r.mtime };
        CACHE.set(key, { data, s: JSON.stringify(data), at: Date.now() });
        setDirty(false); toast("Сохранено"); show(data); if (opts.onSaved) opts.onSaved();
      } catch (x) { err.textContent = x.message; }
    };
    ta.addEventListener("input", () => setDirty(ta.value !== cur.text));
    ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
      if (e.key === "Tab") { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText("  ", s, ta.selectionEnd, "end"); ta.dispatchEvent(new Event("input")); }
      if (e.key === "Escape") { e.stopPropagation(); cancel(); }
    });
    box.replaceChildren(
      h("div", { class: "fhead row between" }, h("span", { class: "muted s" }, "Ctrl+S — сохранить · Esc — отмена"),
        h("div", { class: "row" }, h("button", { class: "btn small", onclick: cancel }, "Отмена"), h("button", { class: "btn small primary", onclick: save }, "Сохранить"))),
      err, ta);
    setTimeout(() => ta.focus(), 0);
  }
  async function del() {
    if (!confirm(`Удалить «${prettyName(path)}»? Вернуть можно из истории git Базы.`)) return;
    await api("/api/station/file/delete", { scope, id, path }); CACHE.delete(key); toast("Удалено");
    const owner = CACHE.get(scope === "core" ? "core" : "project:" + id);  // убрать файл из кэша, чтобы его не читали заново
    if (owner && owner.data.files) owner.data.files = owner.data.files.filter(f => f.path !== path);
    if (scope === "project") { invalidate("project:" + id); ST.kfile = null; render(); }
    else if (scope === "core") { invalidate("core"); ST.cfile = null; render(); } else if (opts.onSaved) opts.onSaved();
  }
  const hit = CACHE.get(key);
  let shown = hit ? hit.s : null;
  if (hit) show(hit.data); else box.append(h("div", { class: "skeleton" }));
  if (!hit || Date.now() - hit.at > FRESH_MS) {
    fetchShared(key, () => api("/api/station/file/read", { scope, id, path })).then(() => {
      const cur = CACHE.get(key);
      if (cur && cur.s !== shown && box.isConnected && !ST.editing) { shown = cur.s; show(cur.data); }
    }).catch(e => { if (!hit) box.replaceChildren(h("p", { class: "err" }, e.message)); });
  }
  return box;
}
function openFileModal(scope, id, path, title) {
  modal(title || path, close => [fileView(scope, id, path, {}), h("div", { class: "foot" }, h("button", { class: "btn", onclick: () => { if (guard()) { setDirty(false); ST.editing = false; close(); } } }, "Закрыть"))], "wide");
}

// ---------- запуск проверок и действий
function confirmRun(p, name) {
  const cfg = p.gates[name].cfg;
  modal(`Выполнить «${name}»?`, close => [
    cfg.description ? h("p", {}, cfg.description) : null,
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
    () => { open = false; invalidate("project:"); invalidate("overview"); render(); });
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
  const client = h("input", { type: "text", placeholder: "Кто заказчик" });
  const folder = h("input", { type: "text", class: "mono", value: pre.folder || "", placeholder: "C:\\Projects\\acme-shop" });
  const err = h("div", { class: "err" });
  modal("Новый проект", close => [
    h("p", { class: "muted s" }, "Папка с кодом должна уже существовать. В ней ничего не появится: библиотека проекта создаётся в Базе, доступы — в сейфе."),
    h("label", { class: "f" }, h("span", {}, "Название"), title), h("label", { class: "f" }, h("span", {}, "Клиент"), client),
    h("label", { class: "f" }, h("span", {}, "Папка с кодом"), folder), err,
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: async () => {
      const id = pre.id || translit(title.value);
      if (!id) return (err.textContent = "Напишите название");
      close(); await runJob({ kind: "init", id, folder: folder.value, title: title.value, client: client.value }, "Новый проект");
      ST.pid = id; await reload();
    } }, "Создать"))]);
  setTimeout(() => title.focus(), 0);
}

// ---------- СКИЛЫ И АГЕНТЫ
function viewSkills() {
  const side = h("div", { class: "card side" }, cached("overview", getOverview, (ov) => skillList(ov)));
  const detail = cached("overview", getOverview, (ov) => skillDetail(ov), { cls: "card detail" });
  return h("main", { class: "ws" }, side, detail);
}
function skillItems(ov) { return ST.skind === "skill" ? ov.skills : ov.agents; }
function skillList(ov) {
  const items = skillItems(ov);
  if (!ST.sk && items[0]) ST.sk = items[0].id;  // выбор не сбрасываем: свежий список может прийти чуть позже
  const box = h("div", { class: "list" });
  const fill = () => {
    const q = ST.sq.toLowerCase();
    const xs = items.filter(x => !q || (x.title + " " + x.description).toLowerCase().includes(q));
    box.replaceChildren(...(xs.length ? xs.map(x => h("button", { class: "item" + (x.id === ST.sk ? " on" : ""), title: x.description,
      onclick: () => { if (x.id !== ST.sk) stationGo("skills", { sk: x.id, skfile: null }); } },
      h("span", { class: "t" }, x.title), x.synced ? null : h("span", { class: "dot warn", title: "Claude пока не видит" })))
      : [h("div", { class: "empty" }, items.length ? "Ничего не найдено" : ST.skind === "skill" ? "Скилов пока нет" : "Агентов пока нет")]));
  };
  fill();
  return [
    h("div", { class: "seg" },
      h("button", { class: ST.skind === "skill" ? "on" : "", onclick: () => stationGo("skills", { skind: "skill", sk: null, skfile: null }) }, "Скилы ", h("span", { class: "cnt" }, ov.skills.length)),
      h("button", { class: ST.skind === "agent" ? "on" : "", onclick: () => stationGo("skills", { skind: "agent", sk: null, skfile: null }) }, "Агенты ", h("span", { class: "cnt" }, ov.agents.length))),
    h("div", { class: "pad-s row" }, items.length > 7 ? h("input", { type: "text", placeholder: "Найти", value: ST.sq, oninput: (e) => { ST.sq = e.target.value; fill(); } }) : null,
      h("button", { class: "btn small", style: "margin-left:auto", onclick: () => newItem(ST.skind) }, ST.skind === "skill" ? "+ Скил" : "+ Агент")),
    box];
}
function skillDetail(ov) {
  const items = skillItems(ov);
  const cur = items.find(x => x.id === ST.sk) || items[0];
  if (!cur) return h("div", { class: "empty-state" },
    h("h2", {}, ST.skind === "skill" ? "Скилов пока нет" : "Агентов пока нет"),
    h("p", { class: "muted" }, ST.skind === "skill" ? "Скил — это инструкция «как делать»: порядок действий, проверки, шаблоны. Нейросеть берёт его сама, когда задача подходит под описание."
      : "Агент — это роль: кто и зачем выполняет задачу (проверяющий, автор статей…). Оркестратор раздаёт задачи агентам."),
    h("button", { class: "btn primary", onclick: () => newItem(ST.skind) }, ST.skind === "skill" ? "+ Скил" : "+ Агент"));
  const isSkill = ST.skind === "skill";
  const files = isSkill ? cur.files : [cur.id];
  const fpath = isSkill ? (ST.skfile && files.includes(ST.skfile) ? ST.skfile : "SKILL.md") : cur.id;
  return [
    h("div", { class: "phead" }, h("div", {}, h("h1", {}, cur.title), h("div", { class: "row muted s" }, h("span", { class: "mono" }, cur.name),
      cur.synced ? h("span", {}, "· Claude видит") : h("span", { class: "chip warn" }, "Claude пока не видит — сохраните любую правку")))),
    h("div", { class: "note" }, h("b", {}, "Когда применяется: "), cur.description || "—"),
    isSkill && files.length > 1 ? h("nav", { class: "subtabs" }, files.map(f => h("button", { class: f === fpath ? "on" : "", onclick: () => stationGo("skills", { skfile: f }) }, f))) : null,
    fileView(ST.skind, isSkill ? cur.id : "", fpath, { onSaved: () => { invalidate("overview"); } }),
  ];
}
function newItem(kind) {
  const title = h("input", { type: "text", placeholder: kind === "skill" ? "Например: Отчёт клиенту" : "Например: Проверяющий" });
  const desc = h("textarea", { style: "min-height:80px;font-family:inherit;font-size:14px",
    placeholder: kind === "skill" ? "Когда применять: «Еженедельный отчёт клиенту по журналу проекта. Используй, когда просят отчёт для клиента»" : "Кто это и для каких задач: «Проверяет изменения: тесты, дифф, прод»" });
  const err = h("div", { class: "err" });
  modal(kind === "skill" ? "Новый скил" : "Новый агент", close => [
    h("label", { class: "f" }, h("span", {}, "Название — коротко, по-русски"), title),
    h("label", { class: "f" }, h("span", {}, "Когда применять — по этому описанию нейросеть решает, брать ли его"), desc), err,
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Отмена"), h("button", { class: "btn primary", onclick: async () => {
      try { const r = await api("/api/station/new", { kind, title: title.value, description: desc.value }); close();
        invalidate("overview"); stationGo("skills", { skind: kind, sk: r.id, skfile: null }); toast("Создано из шаблона — допишите инструкцию"); }
      catch (x) { err.textContent = x.message; }
    } }, "Создать"))]);
  setTimeout(() => title.focus(), 0);
}

// ---------- ЯДРО: инструкции оркестраторов
const CORE_GROUPS = [
  ["Оркестратор", f => ["AGENTS.md", "core/orchestrator.md", "core/rules.md"].includes(f),
    { "AGENTS.md": "Точка входа", "core/orchestrator.md": "Роль оркестратора", "core/rules.md": "Общие правила" }],
  ["Заметки", f => f.startsWith("core/notes/"), {}],
  ["Память Claude", f => f.startsWith("core/memory/"), { "core/memory/MEMORY.md": "Оглавление памяти" }],
  ["Документы", f => f === "README.md" || f.startsWith("docs/"), { "README.md": "Руководство", "docs/ARCHITECTURE.md": "Архитектура" }],
];
const CORE_ORDER = ["core/orchestrator.md", "core/rules.md", "AGENTS.md"];
const CORE_HINT = {
  "AGENTS.md": "Стартовый файл: его первым читает любая нейросеть, открытая в папке Базы (Claude — через CLAUDE.md).",
  "core/orchestrator.md": "Роль оркестратора: Claude получает её в начале каждой сессии в папке Базы, остальные — по команде vault context.",
  "core/rules.md": "Эти правила получают все нейросети во всех проектах: после сохранения они сразу попадают в глобальные инструкции Claude, Codex и Gemini.",
};
function viewCore() {
  return h("main", { class: "ws one" }, cached("core", getCore, coreDetail, { cls: "card detail" }));
}
function coreDetail(c) {
  setTimeout(() => {  // инструкции ядра подгружаем заранее — открываются мгновенно
    for (const f of c.files) if (/\.md$/i.test(f.path) && f.size < 60000 && f.path !== "core/journal.md") {
      const key = `file:core::${f.path}`;
      if (!CACHE.has(key)) fetchShared(key, () => api("/api/station/file/read", { scope: "core", id: "", path: f.path })).catch(() => {});
    }
  }, 300);
  const tabs = [["docs", "Инструкции"], ["journal", "Журнал"]];
  return [
    h("div", { class: "phead" }, h("div", {}, h("h1", {}, "Ядро"),
      h("div", { class: "muted s" }, "Инструкции оркестраторов: с них начинает любая нейросеть в папке Базы. Общие правила действуют во всех проектах."))),
    h("nav", { class: "subtabs" }, tabs.map(([k, l]) => h("button", { class: ST.ctab === k ? "on" : "", onclick: () => { if (ST.ctab !== k) stationGo("core", { ctab: k }); } },
      l, k === "journal" && c.journal.length ? h("span", { class: "cnt" }, c.journal.length) : null))),
    ST.ctab === "journal" ? projJournal(c, "core") : coreDocs(c),
  ];
}
function coreDocs(c) {
  const has = (f) => c.files.some(x => x.path === f);
  const cf = ST.cfile && has(ST.cfile) ? ST.cfile : CORE_ORDER.find(has) || (c.files[0] || {}).path;
  const tree = h("nav", { class: "tree" }, CORE_GROUPS.map(([title, test, names]) => {
    let files = c.files.filter(f => test(f.path));
    if (title === "Оркестратор") files = CORE_ORDER.map(p => files.find(f => f.path === p)).filter(Boolean);
    if (!files.length && title !== "Заметки") return null;
    return h("div", { class: "grp" }, h("div", { class: "row between" }, h("span", { class: "gt" }, title),
      title === "Заметки" ? h("button", { class: "btn small ghost", title: "Новая заметка", onclick: () => newNote("core", "", "core/notes/",
        (path) => { invalidate("core"); stationGo("core", { ctab: "docs", cfile: path }); }) }, "+") : null),
      files.map(f => h("button", { class: "file" + (f.path === cf ? " on" : ""), title: f.path, onclick: () => { if (f.path !== cf) stationGo("core", { cfile: f.path }); } },
        h("span", {}, names[f.path] || f.title || prettyName(f.path)))));
  }));
  return h("div", { class: "know" }, tree, h("div", { class: "card pad viewer" }, cf ? fileView("core", "", cf, {
    hint: CORE_HINT[cf], onSaved: () => invalidate("core") }) : h("p", { class: "muted" }, "Файлов нет")));
}

// ---------- поиск
function openSearch() {
  if (!(S.state && S.state.authed)) return;
  const q = h("input", { type: "text", placeholder: "Слово из заметки, журнала, правила, скила…" });
  const res = h("div", { class: "results" }, h("p", { class: "muted s" }, "Ищет по ядру, библиотекам всех проектов, скилам и агентам."));
  let t, closeFn;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(go, 200); });
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") { const first = res.querySelector("button.hit"); if (first) first.click(); } });
  async function go() {
    if (q.value.trim().length < 2) return;
    const r = await api("/api/station/search", { q: q.value });
    if (!r.results.length) return res.replaceChildren(h("p", { class: "muted" }, "Ничего не найдено"));
    res.replaceChildren(...r.results.map(x => h("button", { class: "hit", onclick: () => openHit(x) },
      h("div", { class: "row s muted" }, { project: "проект " + x.id, skill: "скил", agent: "агент", core: "ядро" }[x.scope], " · ", prettyName(x.path)),
      h("div", {}, x.snippet))));
  }
  function openHit(x) {
    if (!guard()) return;
    closeFn();
    if (x.scope === "project") stationGo("projects", { pid: x.id, ptab: x.path === "journal.md" ? "journal" : "knowledge", kfile: x.path });
    else if (x.scope === "skill") stationGo("skills", { skind: "skill", sk: x.id, skfile: x.path });
    else if (x.scope === "agent") stationGo("skills", { skind: "agent", sk: x.path });
    else if (x.scope === "core") stationGo("core", { ctab: x.path === "core/journal.md" ? "journal" : "docs", cfile: x.path });
  }
  modal("Поиск", close => { closeFn = close; return [q, res]; }, "wide");
  setTimeout(() => q.focus(), 0);
}
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSearch(); }
});
// Нейросети меняют файлы, пока вас нет: при возвращении на вкладку — тихо сверить данные (без правок в процессе)
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !ST.editing && S.state && S.state.authed && ["core", "projects", "skills"].includes(S.tab)
    && !document.getElementById("modal-root").children.length) render();
});
