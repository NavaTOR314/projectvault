"use strict";
// ProjectVault — веб-интерфейс. Без внешних библиотек; весь текст выводится через textContent.

const S = { state: null, groups: [], settings: {}, tab: "projects", sel: null, revealed: {} };

// ---------- утилиты
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
async function api(path, body) {
  const opt = body === undefined ? { method: "GET" } : {
    method: "POST", headers: { "Content-Type": "application/json", "X-PV": "1" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const j = await r.json().catch(() => ({ error: "Нет ответа от сервера" }));
  if (r.status === 401 && path !== "/api/unlock") { await boot(); throw new Error(j.error); }
  if (!r.ok) throw new Error(j.error || `Ошибка ${r.status}`);
  return j;
}
let toastTimer;
function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), 2600);
}
function fmtDate(s) { if (!s) return "—"; const d = new Date(s); return d.toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }); }
function root(...kids) { const a = document.getElementById("app"); a.replaceChildren(...kids.flat().filter(k => k != null && k !== false)); }
function b64FromBytes(bytes) { let s = ""; for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000)); return btoa(s); }
function b64FromText(t) { return b64FromBytes(new TextEncoder().encode(t)); }
function textFromB64(b) { try { return new TextDecoder("utf-8", { fatal: true }).decode(Uint8Array.from(atob(b), c => c.charCodeAt(0))); } catch { return null; } }

// ---------- запуск
async function boot() {
  S.state = await api("/api/state");
  if (!S.state.initialized && S.state.legacy && S.state.legacy.length) return renderLegacy();
  if (!S.state.initialized) return renderSetup();
  if (!S.state.authed) return renderUnlock();
  await reload();
}
async function reload() {
  const r = await api("/api/groups", {});
  S.groups = r.groups; S.settings = r.settings;
  render();
}

// ---------- вход
function renderLegacy() {
  root(h("div", { class: "center" }, h("div", { class: "auth" },
    h("h1", {}, "Сейф найден в другой папке"),
    h("div", { class: "warn" }, "В папке данных сейфа нет, но существующий сейф лежит в другом месте. Новый создавать не нужно — так можно потерять доступы."),
    h("p", {}, "Где сейчас лежит сейф:"),
    ...S.state.legacy.map((p) => h("p", {}, h("code", {}, p))),
    h("p", {}, "Куда его нужно перенести: ", h("code", {}, S.state.data_dir)),
    h("p", {}, "Скопируйте файлы (vault.enc, vault.enc.bak, папку backups) в эту папку или попросите Claude, затем обновите страницу."))));
}
function renderSetup() {
  const p1 = h("input", { type: "password", autocomplete: "new-password", autofocus: true });
  const p2 = h("input", { type: "password", autocomplete: "new-password" });
  const err = h("div", { class: "err" });
  const go = async (e) => {
    e.preventDefault();
    if (p1.value !== p2.value) return (err.textContent = "Пароли не совпадают");
    try { err.textContent = "Создаю сейф…"; await api("/api/setup", { password: p1.value }); await boot(); }
    catch (x) { err.textContent = x.message; }
  };
  root(h("div", { class: "center" }, h("form", { class: "auth", onsubmit: go },
    h("h1", {}, "Создание сейфа"),
    h("p", {}, "Придумайте мастер-пароль. Им шифруются все доступы клиентов."),
    h("div", { class: "warn" }, "Мастер-пароль невозможно восстановить. Если вы его забудете, доступы будут потеряны. Запишите его в надёжное место (не на этом компьютере)."),
    h("label", { class: "f" }, h("span", {}, "Мастер-пароль (от 10 символов)"), p1),
    h("label", { class: "f" }, h("span", {}, "Повторите"), p2),
    err, h("button", { class: "btn primary", type: "submit" }, "Создать сейф"))));
}
function renderUnlock() {
  const p = h("input", { type: "password", autocomplete: "current-password", autofocus: true });
  const err = h("div", { class: "err" });
  const go = async (e) => {
    e.preventDefault();
    try { err.textContent = "Проверяю…"; await api("/api/unlock", { password: p.value }); await boot(); }
    catch (x) { err.textContent = x.message; p.select(); }
  };
  root(h("div", { class: "center" }, h("form", { class: "auth", onsubmit: go },
    h("h1", {}, "Сейф заблокирован"),
    h("p", {}, "Введите мастер-пароль. Пока сейф заблокирован, команды vault (и Claude) не получат ни одного доступа."),
    h("label", { class: "f" }, h("span", {}, "Мастер-пароль"), p),
    err, h("button", { class: "btn primary", type: "submit" }, "Открыть"))));
  setTimeout(() => p.focus(), 0);
}

// ---------- основной экран
const TABS = [["core", "Ядро"], ["projects", "Проекты"], ["skills", "Скилы и агенты"], ["agent", "Доступы агентов"],
  ["personal", "Личное"], ["audit", "Журнал доступа"], ["settings", "Настройки"]];

function render() {
  const header = h("header", {},
    h("div", { class: "brand" }, h("img", { src: "/favicon.svg", alt: "" }), "База"),
    h("nav", { class: "tabs" }, TABS.map(([k, label]) =>
      h("button", { class: S.tab === k ? "on" : "", onclick: () => { if (k === S.tab || !guard()) return; setDirty(false); ST.editing = false; S.tab = k; S.sel = null; render(); } }, label))),
    h("div", { class: "spacer" }),
    h("button", { class: "btn ghost", onclick: openSearch, title: "Поиск по проектам, журналам, заметкам, скилам" }, "Поиск  Ctrl+K"),
    h("button", { class: "btn", onclick: async () => { if (!guard()) return; await api("/api/lock", {}); boot(); } }, "Заблокировать"));

  const pending = S.groups.filter(g => g.status === "closed" && g.secrets.some(s => !s.revoked));
  const banner = pending.length ? h("div", { class: "banner" },
    `Закрытые проекты с неотозванными доступами: `,
    pending.map((g, i) => [i ? ", " : "", h("button", { onclick: () => openGroup(g) }, g.title)]),
    ". Попросите клиента отозвать доступы и отметьте их.") : null;

  let body;
  if (S.tab === "core") body = viewCore();
  else if (S.tab === "projects") body = viewProjects();
  else if (S.tab === "skills") body = viewSkills();
  else if (S.tab === "audit") body = h("div", { class: "single" }, renderAudit());
  else if (S.tab === "settings") body = h("div", { class: "single" }, renderSettings());
  else body = h("main", {}, renderList(), renderDetail());
  keepScroll(() => root(header, banner, body));
}
function openGroup(g) {
  if (g.section !== "project") { S.tab = g.section; S.sel = g.id; return render(); }
  stationGo("projects", { pid: g.name, ptab: "access" });
}

const NEW_LABEL = { project: "Новый проект", agent: "Новый агент / MCP", personal: "Новая запись" };

function renderList() {
  const groups = S.groups.filter(g => g.section === S.tab)
    .sort((a, b) => (a.status === "closed") - (b.status === "closed") || a.title.localeCompare(b.title));
  if (!S.sel && groups.length) S.sel = groups[0].id;
  return h("div", { class: "card" },
    h("div", { class: "side-head" }, h("h2", {}, S.state.sections[S.tab]),
      h("button", { class: "btn small", onclick: () => editGroup(null) }, "+ Добавить")),
    h("div", { class: "list" },
      groups.length ? groups.map(g => h("button", { class: "item" + (g.id === S.sel ? " on" : ""), onclick: () => { S.sel = g.id; render(); } },
        h("div", { class: "row between" }, h("span", { class: "t" }, g.title), statusBadge(g.status)),
        h("div", { class: "s mono" }, g.name, " · ", `${g.secrets.length} секр.`)))
      : h("div", { class: "empty" }, "Пока пусто. Нажмите «+ Добавить».")));
}
function statusBadge(st) { return h("span", { class: "badge " + st }, S.state.statuses[st] || st); }

function renderDetail() {
  const g = S.groups.find(x => x.id === S.sel && x.section === S.tab);
  if (!g) return h("div", { class: "card detail" }, h("p", { class: "muted" }, "Выберите запись слева или создайте новую."),
    h("button", { class: "btn primary", onclick: () => editGroup(null) }, NEW_LABEL[S.tab]));
  const closed = g.status === "closed";
  return h("div", { class: "card detail" },
    h("div", { class: "row between" },
      h("div", {}, h("h1", {}, g.title), h("div", { class: "row" }, h("code", {}, g.name), statusBadge(g.status))),
      h("div", { class: "row" },
        h("button", { class: "btn", onclick: () => editGroup(g) }, "Изменить"),
        h("button", { class: "btn danger", onclick: () => deleteGroup(g) }, "Удалить"))),
    h("div", { class: "kv" },
      h("div", {}, "Описание"), h("div", {}, g.description || "—"),
      h("div", {}, "Папка проекта"), h("div", { class: "mono" }, g.folder || "— (появится после vault init)"),
      h("div", {}, "Создан"), h("div", {}, fmtDate(g.created)),
      closed ? [h("div", {}, "Закрыт"), h("div", {}, fmtDate(g.closed_at))] : null),
    h("div", { class: "row between" }, h("h2", { style: "font-size:16px;margin:8px 0 0" }, "Доступы"),
      h("button", { class: "btn primary", onclick: () => editSecret(g, null) }, "+ Добавить доступ")),
    closed ? h("p", { class: "muted" }, "Проект закрыт: команды vault больше не выдают эти доступы. Отметьте каждый доступ, когда клиент его отзовёт.") : null,
    g.secrets.length ? secretsTable(g) : h("p", { class: "muted" }, "Доступов пока нет."),
    claudeHint(g));
}

function secretsTable(g) {
  const closed = g.status === "closed";
  return h("table", { class: "secrets" },
    h("thead", {}, h("tr", {}, h("th", {}, "Название"), h("th", {}, "Переменные (что видит Claude)"), h("th", {}, "Изменён"), h("th", {}))),
    h("tbody", {}, g.secrets.map(s => {
      const rev = S.revealed[s.id];
      return h("tr", {},
        h("td", {}, h("div", { class: "name" }, s.name), h("div", { class: "muted", style: "font-size:12px" }, s.type_label),
          s.note ? h("div", { class: "muted", style: "font-size:12px" }, s.note) : null,
          closed ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: s.revoked, onchange: (e) => setRevoked(g, s, e.target.checked) }), "Отозван клиентом") : null),
        h("td", {}, h("div", { class: "envs" }, s.fields.filter(f => f.set).map(f =>
          h("div", { class: "env" }, f.env, " = ",
            f.hidden ? h("span", { class: "hid", title: f.kind === "file" ? "Содержимое файла хранится внутри сейфа в зашифрованном виде. При запуске команды создаётся временная копия и сразу удаляется." : null },
              f.kind === "file" ? "•••• файл внутри сейфа (скрыто)" : "•••• (скрыто)")
              : h("span", { class: "val" }, f.value)))),
          rev ? h("div", { class: "reveal" }, s.fields.filter(f => rev[f.key]).map(f =>
            h("div", {}, `${f.label}: `, f.kind === "file" ? (textFromB64(rev[f.key]) ?? "‹двоичный файл›") : rev[f.key]))) : null),
        h("td", { class: "muted", style: "font-size:12px;white-space:nowrap" }, fmtDate(s.updated)),
        h("td", {}, h("div", { class: "actions" },
          h("button", { class: "btn small", onclick: () => toggleReveal(g, s) }, rev ? "Скрыть" : "Показать"),
          h("button", { class: "btn small", onclick: () => copySecret(g, s) }, "Копировать"),
          h("button", { class: "btn small", onclick: () => editSecret(g, s) }, "Изменить"),
          s.history ? h("button", { class: "btn small", onclick: () => showHistory(g, s) }, `История (${s.history})`) : null,
          h("button", { class: "btn small danger", onclick: () => deleteSecret(g, s) }, "Удалить"))));
    })));
}

function claudeHint(g) {
  const ex = g.secrets[0];
  return h("div", { class: "hint" },
    h("b", {}, "Как Claude пользуется этими доступами"), h("br"),
    "Claude видит только названия и открытые поля. Значения подставляются в момент запуска и маскируются в выводе:",
    h("code", {}, `vault list -g ${g.name}`),
    h("code", {}, `vault run -g ${g.name} -- <команда>`),
    h("code", {}, `vault render -g ${g.name} config.tpl config.php`),
    ex && ex.type === "server" ? h("code", {}, `vault ssh -g ${g.name} ${ex.name} -- uptime`) : null,
    g.section === "agent" ? h("code", {}, `claude mcp add ${g.name} -- vault run -g ${g.name} -- npx -y <mcp-пакет>`) : null);
}

// ---------- действия с секретами
async function toggleReveal(g, s) {
  if (S.revealed[s.id]) { delete S.revealed[s.id]; return render(); }
  const r = await api("/api/secret/reveal", { group_id: g.id, id: s.id });
  S.revealed[s.id] = r.values; render();
  setTimeout(() => { if (S.revealed[s.id]) { delete S.revealed[s.id]; render(); } }, 30000);
}
async function copySecret(g, s) {
  const r = await api("/api/secret/reveal", { group_id: g.id, id: s.id });
  const f = s.fields.find(x => x.hidden && x.set && x.kind !== "file") || s.fields.find(x => x.set);
  let v = r.values[f.key];
  if (f.kind === "file") v = textFromB64(v) ?? v;
  await navigator.clipboard.writeText(v);
  toast(`Скопировано: ${f.label}. Не вставляйте это в чат с ИИ.`);
}
async function setRevoked(g, s, val) { await api("/api/secret/revoked", { group_id: g.id, id: s.id, revoked: val }); await reload(); }
async function deleteSecret(g, s) {
  if (!confirm(`Удалить ${s.name} из «${g.title}»? Восстановить можно только из резервной копии сейфа.`)) return;
  await api("/api/secret/delete", { group_id: g.id, id: s.id }); await reload(); toast("Удалено");
}
async function showHistory(g, s) {
  const r = await api("/api/secret/history", { group_id: g.id, id: s.id });
  modal("История " + s.name, close => [
    h("p", { class: "muted" }, "Предыдущие значения хранятся в сейфе (до 10 версий). Восстановление сделает выбранную версию текущей."),
    r.history.map(v => h("div", { class: "row between", style: "padding:6px 0;border-bottom:1px solid var(--line)" },
      h("span", {}, "Версия от ", fmtDate(v.at)),
      h("button", { class: "btn small", onclick: async () => { await api("/api/secret/restore", { group_id: g.id, id: s.id, index: v.index }); close(); await reload(); toast("Версия восстановлена"); } }, "Восстановить"))),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Закрыть"))]);
}

function editSecret(g, s) {
  const types = S.state.types;
  const name = h("input", { type: "text", value: s ? s.name : "", placeholder: "НАПРИМЕР: INSTAGRAM_TOKEN", class: "mono",
    oninput: (e) => { const p = e.target.selectionStart; e.target.value = e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"); e.target.setSelectionRange(p, p); } });
  const type = h("select", {}, Object.entries(types).map(([k, t]) => h("option", { value: k }, t.label)));
  type.value = s ? s.type : "token";
  const hideAll = h("input", { type: "checkbox", checked: s ? s.hide_all : false });
  const note = h("input", { type: "text", value: s ? s.note : "", placeholder: "Например: выдан до 31.12, только чтение" });
  const box = h("div");
  const inputs = {};
  const err = h("div", { class: "err" });

  function fieldsUI() {
    box.replaceChildren();
    for (const f of types[type.value].fields) {
      const existing = s && s.type === type.value ? s.fields.find(x => x.key === f.key) : null;
      const keep = existing && existing.set && f.secret;
      const ph = keep ? "оставьте пустым, чтобы не менять" : (f.default || "");
      let input;
      if (f.kind === "file") {
        const file = h("input", { type: "file" });
        const txt = h("textarea", { placeholder: keep ? "оставьте пустым, чтобы не менять" : "…или вставьте содержимое файла сюда" });
        input = { get: async () => file.files[0] ? b64FromBytes(new Uint8Array(await file.files[0].arrayBuffer())) : (txt.value ? b64FromText(txt.value) : "") };
        box.append(h("label", { class: "f" }, h("span", {}, f.label + (f.optional ? "" : " *")), file, h("div", { style: "height:6px" }), txt));
      } else if (f.kind === "multiline") {
        const el = h("textarea", { placeholder: ph });
        input = { get: async () => el.value };
        box.append(h("label", { class: "f" }, h("span", {}, f.label + (f.optional ? "" : " *")), el));
      } else {
        const el = h("input", { type: f.secret ? "password" : "text", placeholder: ph, autocomplete: "off",
          value: existing && !f.secret && existing.value ? existing.value : "" });
        const show = f.secret ? h("button", { type: "button", class: "btn small ghost", onclick: () => { el.type = el.type === "password" ? "text" : "password"; } }, "показать") : null;
        input = { get: async () => el.value };
        box.append(h("label", { class: "f" }, h("span", {}, f.label + (f.optional ? "" : " *"), " ",
          h("span", { class: "muted mono", "data-env": f.env }, `→ ${(name.value || "ИМЯ")}${f.env}`)), h("div", { class: "row", style: "flex-wrap:nowrap" }, el, show)));
      }
      inputs[f.key] = input;
    }
  }
  type.addEventListener("change", fieldsUI);
  name.addEventListener("input", () => box.querySelectorAll("[data-env]").forEach(sp => { sp.textContent = `→ ${(name.value || "ИМЯ")}${sp.dataset.env}`; }));
  fieldsUI();

  modal(s ? `Изменить ${s.name}` : `Новый доступ — ${g.title}`, close => [
    h("label", { class: "f" }, h("span", {}, "Название (так его увидит Claude)"), name),
    h("label", { class: "f" }, h("span", {}, "Тип"), type),
    box,
    h("label", { class: "f" }, h("span", {}, "Заметка (видна Claude)"), note),
    h("label", { class: "check" }, hideAll, h("span", {}, "Скрыть от Claude и логины/адреса (по умолчанию он видит логин, хост, порт — но не пароли, токены и ключи)")),
    err,
    h("div", { class: "foot" },
      h("button", { class: "btn", onclick: close }, "Отмена"),
      h("button", { class: "btn primary", onclick: async () => {
        try {
          const values = {};
          for (const [k, inp] of Object.entries(inputs)) values[k] = await inp.get();
          await api("/api/secret/save", { group_id: g.id, id: s ? s.id : null, name: name.value, type: type.value, values, hide_all: hideAll.checked, note: note.value });
          close(); delete S.revealed[s && s.id]; await reload(); toast(s ? "Сохранено" : "Доступ добавлен");
        } catch (x) { err.textContent = x.message; }
      } }, "Сохранить"))]);
  setTimeout(() => (s ? null : name.focus()), 0);
}

// ---------- проекты
function editGroup(g) {
  const sec = g ? g.section : (S.state.sections[S.tab] ? S.tab : "project");
  const title = h("input", { type: "text", value: g ? g.title : "", placeholder: "Например: Интернет-магазин Acme" });
  const name = h("input", { type: "text", class: "mono", value: g ? g.name : "", placeholder: "acme-shop" });
  let nameTouched = !!g;
  name.addEventListener("input", () => { nameTouched = true; name.value = name.value.toLowerCase().replace(/[^a-z0-9_-]/g, "-"); });
  title.addEventListener("input", () => { if (!nameTouched) name.value = translit(title.value); });
  const section = h("select", {}, Object.entries(S.state.sections).map(([k, v]) => h("option", { value: k }, v)));
  section.value = sec;
  const status = h("select", {}, Object.entries(S.state.statuses).map(([k, v]) => h("option", { value: k }, v)));
  status.value = g ? g.status : "active";
  const desc = h("textarea", { style: "min-height:60px;font-family:inherit;font-size:14px" }); desc.value = g ? g.description : "";
  const folder = h("input", { type: "text", class: "mono", value: g ? g.folder : "", placeholder: "C:\\Projects\\acme-shop" });
  const err = h("div", { class: "err" });
  modal(g ? "Изменить" : NEW_LABEL[sec], close => [
    h("label", { class: "f" }, h("span", {}, "Название"), title),
    h("label", { class: "f" }, h("span", {}, "Код (для команд vault, латиницей)"), name),
    h("label", { class: "f" }, h("span", {}, "Раздел"), section),
    h("label", { class: "f" }, h("span", {}, "Статус"), status),
    h("label", { class: "f" }, h("span", {}, "Описание (видно Claude)"), desc),
    h("label", { class: "f" }, h("span", {}, "Папка проекта"), folder),
    h("p", { class: "muted", style: "font-size:12px" }, "Статус «Закрыт» сразу запрещает выдачу доступов и включает напоминание об отзыве."),
    err,
    h("div", { class: "foot" },
      h("button", { class: "btn", onclick: close }, "Отмена"),
      h("button", { class: "btn primary", onclick: async () => {
        try {
          const r = await api("/api/group/save", { id: g ? g.id : null, title: title.value, name: name.value, section: section.value, status: status.value, description: desc.value, folder: folder.value });
          close();
          if (r.group.section === "project") { if (!g) ST.pid = r.group.name; S.tab = "projects"; }
          else { S.tab = r.group.section; S.sel = r.group.id; }
          await reload();
        } catch (x) { err.textContent = x.message; }
      } }, "Сохранить"))]);
  setTimeout(() => title.focus(), 0);
}
async function deleteGroup(g) {
  if (!confirm(`Удалить «${g.title}» вместе со всеми доступами (${g.secrets.length})? Восстановить можно только из резервной копии сейфа.`)) return;
  await api("/api/group/delete", { id: g.id }); S.sel = null; await reload(); toast("Удалено");
}
function translit(s) {
  const m = { а:"a",б:"b",в:"v",г:"g",д:"d",е:"e",ё:"e",ж:"zh",з:"z",и:"i",й:"y",к:"k",л:"l",м:"m",н:"n",о:"o",п:"p",р:"r",с:"s",т:"t",у:"u",ф:"f",х:"h",ц:"c",ч:"ch",ш:"sh",щ:"sch",ъ:"",ы:"y",ь:"",э:"e",ю:"yu",я:"ya" };
  return s.toLowerCase().split("").map(c => m[c] ?? c).join("").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);
}

// ---------- журнал и настройки
const ACTIONS = { setup: "Сейф создан", unlock: "Разблокирован", unlock_failed: "Неверный пароль", lock: "Заблокирован", autolock: "Автоблокировка",
  group_save: "Проект сохранён", group_delete: "Проект удалён", group_create: "Проект создан (vault init)", group_link: "Папка привязана (vault init)",
  secret_add: "Доступ добавлен", secret_edit: "Доступ изменён", secret_delete: "Доступ удалён", secret_reveal: "Просмотр значения в интерфейсе",
  secret_restore: "Версия восстановлена", secret_revoked: "Отмечен как отозванный", secret_unrevoked: "Снята отметка «отозван»",
  secret_generated: "Сгенерировано новое значение", run: "vault run", render: "vault render", push: "vault push", ssh: "vault ssh", pipe: "vault pipe", gen: "vault gen", password_change: "Мастер-пароль изменён" };

function renderAudit() {
  const wrap = h("div", { class: "card section" }, h("h2", {}, "Журнал"), h("p", { class: "muted" }, "Загрузка…"));
  api("/api/audit", {}).then(r => {
    wrap.replaceChildren(h("h2", {}, "Журнал"),
      h("p", { class: "muted" }, "Каждое использование доступов: кто (интерфейс или команда vault), когда и какой командой. Значения секретов здесь не пишутся."),
      h("table", { class: "audit" }, h("thead", {}, h("tr", {}, ["Когда", "Действие", "Проект", "Детали"].map(t => h("th", {}, t)))),
        h("tbody", {}, r.items.map(i => h("tr", {}, h("td", { style: "white-space:nowrap" }, fmtDate(i.at)),
          h("td", {}, ACTIONS[i.action] || i.action, i.source === "cli" ? h("span", { class: "badge", style: "margin-left:6px" }, "vault") : null),
          h("td", { class: "mono" }, i.group || ""), h("td", { class: "d" }, i.detail || ""))))));
  }).catch(e => wrap.replaceChildren(h("p", { class: "err" }, e.message)));
  return wrap;
}

function renderSettings() {
  const lockMin = h("input", { type: "number", min: 5, max: 1440, value: S.settings.autolock_min, style: "max-width:140px" });
  const old = h("input", { type: "password", autocomplete: "current-password" });
  const n1 = h("input", { type: "password", autocomplete: "new-password" });
  const n2 = h("input", { type: "password", autocomplete: "new-password" });
  const err = h("div", { class: "err" });
  return [
    h("div", { class: "card section" }, h("h2", {}, "Автоблокировка"),
      h("label", { class: "f" }, h("span", {}, "Блокировать сейф после бездействия, минут"), lockMin),
      h("button", { class: "btn primary", onclick: async () => { try { await api("/api/settings", { autolock_min: +lockMin.value }); await reload(); toast("Сохранено"); } catch (x) { toast(x.message); } } }, "Сохранить")),
    h("div", { class: "card section" }, h("h2", {}, "Сменить мастер-пароль"),
      h("label", { class: "f" }, h("span", {}, "Текущий"), old),
      h("label", { class: "f" }, h("span", {}, "Новый (от 10 символов)"), n1),
      h("label", { class: "f" }, h("span", {}, "Повторите новый"), n2), err,
      h("button", { class: "btn primary", onclick: async () => {
        if (n1.value !== n2.value) return (err.textContent = "Пароли не совпадают");
        try { err.textContent = "Перешифровываю…"; await api("/api/password", { old: old.value, new: n1.value }); err.textContent = ""; old.value = n1.value = n2.value = ""; toast("Мастер-пароль изменён"); }
        catch (x) { err.textContent = x.message; }
      } }, "Сменить")),
    h("div", { class: "card section" }, h("h2", {}, "Резервные копии"),
      h("p", {}, "Сейф хранится в зашифрованном файле, копии делаются автоматически при каждом изменении (одна в день, последние 30):"),
      h("code", {}, S.state.data_dir),
      h("p", { class: "muted" }, "Папку backups можно копировать в облако: без мастер-пароля файлы бесполезны.")),
  ];
}

// ---------- модальное окно
function modal(title, build, cls, onClose) {
  const rootEl = document.getElementById("modal-root");
  let closed = false;
  const close = () => { if (closed) return; closed = true; rootEl.replaceChildren(); document.removeEventListener("keydown", esc); if (onClose) onClose(); };
  const esc = (e) => { if (e.key === "Escape" && !(typeof ST !== "undefined" && ST.dirty)) close(); };
  document.addEventListener("keydown", esc);
  const bg = h("div", { class: "modal-bg", onmousedown: (e) => { if (e.target === bg && !(typeof ST !== "undefined" && ST.dirty)) close(); } },
    h("div", { class: "modal" + (cls ? " " + cls : ""), role: "dialog", "aria-modal": "true" }, h("h2", {}, title), build(close)));
  rootEl.replaceChildren(bg);
}

window.addEventListener("unhandledrejection", (e) => toast(e.reason && e.reason.message || "Ошибка"));
boot();
