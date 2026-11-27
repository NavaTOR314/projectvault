"""API интерфейса Базы: сводка, ядро, проекты, знания (чтение и правка), журнал, проверки и действия, скилы, поиск.

Вызывается из server.py только после проверки сессии интерфейса. Файлы — только внутри Базы и только
текстовые; папку данных сейфа (data/) не трогает. Проверки и действия запускаются через `vault`, как из консоли:
те же ограничители, то же маскирование.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import station
import vault_core as core

TEXT_EXT = {".md", ".json", ".txt", ".py", ".ps1", ".sh", ".yml", ".yaml"}
MAX_FILE = 1_000_000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
GROUPS_LOCK = threading.Lock()

SKILL_TPL = """---
name: {name}
description: {description}
---

# {title}

Когда применять: …

## Шаги

1. …

## Проверка результата

- …

## Частые ошибки

- …
"""

AGENT_TPL = """---
name: {name}
description: {description}
station: true
---

# {title}

Ты — {title}. Отвечаешь пользователю по-русски.

## Задача

…

## Как работаешь

1. Начни с `vault context` в папке проекта.
2. …

## Отчёт

Что сделано, чем подтверждено, что не сделано и почему.
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _mtime(p: Path) -> str:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(p.stat().st_mtime))
    except OSError:
        return ""


# ---------------------------------------------------------------- пути

def _base(scope: str, ident: str, err) -> Path:
    st = station.root()
    if scope == "project":
        try:
            return Path(station.load_project(ident)["_dir"])
        except station.StationError as e:
            raise err(404, str(e))
    if scope == "skill":
        if not NAME_RE.match(ident or ""):
            raise err(400, "неверное имя скила")
        return st / "skills" / ident
    if scope == "agent":
        return st / "agents"
    if scope == "core":
        return st
    raise err(400, "неизвестный раздел")


def _resolve(scope: str, ident: str, rel: str, err, must_exist: bool = True) -> Path:
    rel = (rel or "").replace("\\", "/").strip("/")
    if not rel or rel.startswith(".") or "/." in rel or ".." in rel.split("/") or ":" in rel:
        raise err(400, "недопустимый путь")
    if scope == "core" and not (rel in ("AGENTS.md", "README.md") or rel.startswith("core/")
                                or re.fullmatch(r"docs/[\w.-]+\.md", rel)):
        raise err(403, "в ядре доступны только AGENTS.md, README.md, core/ и docs/*.md")
    base = _base(scope, ident, err).resolve()
    full = (base / rel).resolve()
    if base != full and base not in full.parents:
        raise err(403, "путь вне раздела")
    data = core.data_dir().resolve()
    if full == data or data in full.parents:
        raise err(403, "данные сейфа недоступны")
    if full.suffix.lower() not in TEXT_EXT:
        raise err(400, "можно открывать только текстовые файлы (.md, .json, .txt, .py …)")
    if must_exist and not full.is_file():
        raise err(404, f"нет файла {rel}")
    return full


def _md_title(f: Path, index: dict[Path, str]) -> str:
    """Человеческое название файла: из оглавления памяти (MEMORY.md) или первого заголовка «# …»."""
    if f in index:
        return index[f]
    if f.suffix.lower() != ".md" or f.stat().st_size > 200_000:
        return ""
    try:
        head = f.read_text("utf-8", "replace")[:4000]
    except OSError:
        return ""
    return station._title(head, "")


def _memory_index(root: Path) -> dict[Path, str]:
    """Строки оглавления «- [Название](файл.md) — …» во всех MEMORY.md под root."""
    out = {}
    for idx in root.rglob("MEMORY.md"):
        try:
            for m in re.finditer(r"\[([^\]]+)\]\(([^)\s]+\.md)\)", idx.read_text("utf-8", "replace")):
                out[(idx.parent / m[2]).resolve()] = m[1]
        except OSError:
            pass
    return out


def _tree(base: Path, rel_dirs: list[str]) -> list[dict]:
    out = []
    for d in rel_dirs:
        root = base / d if d else base
        if not root.is_dir():
            continue
        index = _memory_index(root)
        for f in sorted(root.rglob("*")):
            if f.is_file() and f.suffix.lower() in TEXT_EXT and "__pycache__" not in f.parts:
                out.append({"path": f.relative_to(base).as_posix(), "size": f.stat().st_size, "mtime": _mtime(f),
                            "title": _md_title(f.resolve(), index)})
    return out


# ---------------------------------------------------------------- сводка и проект

def _checks_state(p: dict, commit: str | None) -> list[dict]:
    stamps = station.load_stamps(p["id"])
    out = []
    for name, cmd in (p.get("checks") or {}).items():
        s = stamps.get(name)
        out.append({"name": name, "cmd": cmd, "ok": station.stamp_valid(p, name, commit),
                    "stamp_commit": (s or {}).get("commit"), "stamp_at": (s or {}).get("at")})
    return out


def _summary(p: dict, groups: dict) -> dict:
    st = station.code_state(p["folder"]) if p.get("folder") and Path(p["folder"]).is_dir() else {"git": False}
    entries = station.journal_entries(p)
    lock = station.get_lock(p["id"])
    acts = station.load_state(p["id"]).get("actions", {})
    g = groups.get(p.get("vault_group") or p["id"])
    lib = Path(p["_dir"])
    mt = max([f.stat().st_mtime for f in lib.rglob("*") if f.is_file()] or [0])
    return {
        "id": p["id"], "title": p.get("title", p["id"]), "client": p.get("client", ""), "status": p.get("status", "active"),
        "folder": p.get("folder", ""), "repo": p.get("repo", ""), "vault_group": p.get("vault_group") or p["id"],
        "secrets": g["secrets"] if g else None, "group_id": g["id"] if g else None,
        "git": st, "checks": _checks_state(p, st.get("commit")),
        "lock": lock if lock and not lock.get("stale") else None,
        "actions_done": acts, "last_entry": entries[0] if entries else None, "next": station.next_items(p),
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mt)) if mt else "",
    }


def overview(groups: dict) -> dict:
    sk, ag = skills_list(), agents_list()
    if not all(x["synced"] for x in sk + ag):  # подключить к Claude то, что ещё не подключено (без кнопок)
        try:
            sync_claude()
            sk, ag = skills_list(), agents_list()
        except OSError:
            pass
    projects = [_summary(p, groups) for p in station.all_projects()]
    known = {x["vault_group"] for x in projects}
    orphan = [{"name": n, "title": g["title"], "group_id": g["id"], "folder": g.get("folder", ""), "secrets": g["secrets"],
               "status": g["status"]} for n, g in groups.items() if n not in known and g["section"] == "project"]
    ids = {x["id"] for x in projects}
    pgroups = [{"name": g["name"], "projects": [i for i in g["projects"] if i in ids]} for g in station.load_groups()]
    return {"projects": projects, "project_groups": pgroups, "orphan_groups": orphan, "skills": sk, "agents": ag,
            "station": str(station.root())}


def core_files() -> list[dict]:
    st = station.root()
    top = [{"path": n, "size": (st / n).stat().st_size, "mtime": _mtime(st / n), "title": ""}
           for n in ("AGENTS.md", "README.md") if (st / n).is_file()]  # корень не обходим: там .venv и data
    return top + _tree(st, ["core", "docs"])


def core_detail() -> dict:
    """Ядро: инструкции оркестраторов, общие правила, журнал, заметки, память и документы Базы."""
    c = station.core_entity()
    return {"id": "core", "title": "Ядро", "files": core_files(), "journal": station.journal_entries(c)[:200],
            "next": station.next_items(c), "station": str(station.root())}


def project_detail(pid: str, groups: dict, err) -> dict:
    try:
        p = station.load_project(pid)
    except station.StationError as e:
        raise err(404, str(e))
    s = _summary(p, groups)
    base = Path(p["_dir"])
    files = [x for x in _tree(base, [""]) if not x["path"].startswith("actions/")]
    files += _tree(base, ["actions"])
    gates = {}
    for name, cfg in (p.get("actions") or {}).items():
        try:
            fails = station.gate_failures(p, name, "интерфейс", s["git"] if s["git"].get("git") else None)
        except station.StationError as e:
            fails = [str(e)]
        gates[name] = {"cfg": cfg, "fails": fails, "last": s["actions_done"].get(name)}
    s.update({"files": files, "journal": station.journal_entries(p)[:200], "gates": gates,
              "guard": p.get("guard") or {}, "card": {k: v for k, v in p.items() if not k.startswith("_")}})
    return s


# ---------------------------------------------------------------- скилы и агенты

def _claude_home() -> Path:
    return Path.home() / ".claude"


def skills_list() -> list[dict]:
    out = []
    for s in station.skills():
        d = Path(s["path"]).parent
        link = _claude_home() / "skills" / d.name
        try:
            synced = link.exists() and link.resolve() == d.resolve()
        except OSError:
            synced = False
        out.append({**s, "id": d.name, "synced": synced, "mtime": _mtime(Path(s["path"])),
                    "files": [x["path"] for x in _tree(d, [""])]})
    return out


def agents_list() -> list[dict]:
    out = []
    for a in station.agents():
        f = Path(a["path"])
        dst = _claude_home() / "agents" / f.name
        synced = dst.is_file() and dst.read_text("utf-8", "replace") == f.read_text("utf-8", "replace")
        out.append({**a, "id": f.name, "synced": synced, "mtime": _mtime(f)})
    return out


_TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u",
                "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def slug(title: str) -> str:
    s = "".join(_TR.get(c, c) for c in (title or "").lower())
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60]


def sync_claude() -> None:
    """Скилы Базы видны Claude через связанные папки (правка сразу видна), агенты — копией (обновляем при сохранении)."""
    home = _claude_home()
    (home / "skills").mkdir(parents=True, exist_ok=True)
    for s in station.skills():
        src = Path(s["path"]).parent
        dst = home / "skills" / src.name
        if not dst.exists():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], capture_output=True,
                           creationflags=station.NO_WINDOW, check=False)
    (home / "agents").mkdir(parents=True, exist_ok=True)
    for a in station.agents():
        src = Path(a["path"])
        dst = home / "agents" / src.name
        if not dst.exists() or "station: true" in dst.read_text("utf-8", "replace"):
            dst.write_text(src.read_text("utf-8"), "utf-8")


def new_item(kind: str, title: str, description: str, err) -> dict:
    title = " ".join((title or "").split())
    name = slug(title)
    if not title or not NAME_RE.match(name or ""):
        raise err(400, "напишите короткое название, например «Отчёт клиенту»")
    description = " ".join((description or "").split()) or "Когда применять: …"
    if kind == "skill":
        d = station.root() / "skills" / name
        if d.exists():
            raise err(400, f"скил {name} уже есть")
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(SKILL_TPL.format(name=name, description=description, title=title), "utf-8")
        sync_claude()
        return {"scope": "skill", "id": name, "path": "SKILL.md"}
    if kind == "agent":
        f = station.root() / "agents" / f"{name}.md"
        if f.exists():
            raise err(400, f"агент {name} уже есть")
        f.parent.mkdir(exist_ok=True)
        f.write_text(AGENT_TPL.format(name=name, description=description, title=title), "utf-8")
        sync_claude()
        return {"scope": "agent", "id": f.name, "path": f.name}
    raise err(400, "неизвестный тип")


# ---------------------------------------------------------------- файлы

def read_file(scope: str, ident: str, rel: str, err) -> dict:
    f = _resolve(scope, ident, rel, err)
    if f.stat().st_size > MAX_FILE:
        raise err(413, "файл слишком большой для просмотра")
    text = f.read_text("utf-8", "replace")
    return {"text": text, "hash": _sha(text), "mtime": _mtime(f), "path": rel}


def save_file(scope: str, ident: str, rel: str, text: str, prev_hash: str | None, err) -> dict:
    f = _resolve(scope, ident, rel, err, must_exist=False)
    text = text.replace("\r\n", "\n")
    if f.exists():
        cur = f.read_text("utf-8", "replace")
        if prev_hash != _sha(cur):
            raise err(409, "файл изменился после того, как вы его открыли (скорее всего, его дописала нейросеть). "
                           "Ваш текст остался в редакторе: скопируйте его, нажмите «Отмена», откройте файл заново и внесите правку.")
    elif prev_hash:
        raise err(409, "файл удалён после того, как вы его открыли")
    if f.name == "project.json" and scope == "project":
        try:
            data = json.loads(text)
        except ValueError as e:
            raise err(400, f"карточка проекта — неверный JSON: {e}")
        if not isinstance(data, dict) or data.get("id") != ident:
            raise err(400, f"в карточке должно остаться \"id\": \"{ident}\"")
        for k in ("checks", "actions", "guard"):
            if k in data and not isinstance(data[k], dict):
                raise err(400, f"«{k}» должен быть объектом {{…}}")
    if len(text.encode("utf-8")) > MAX_FILE:
        raise err(413, "слишком большой текст")
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if scope in ("skill", "agent"):
        sync_claude()  # Claude сразу видит правку
    if scope == "core" and rel == "core/rules.md":
        station.sync_rules()  # общие правила сразу попадают в глобальные инструкции нейросетей
    return {"ok": True, "hash": _sha(text), "mtime": _mtime(f)}


def delete_file(scope: str, ident: str, rel: str, err) -> dict:
    f = _resolve(scope, ident, rel, err)
    allowed = re.match(r"(notes|memory)/", rel) if scope == "project" else scope == "core" and re.match(r"core/(notes|memory)/", rel)
    if not allowed:
        raise err(403, "удалять можно только заметки и файлы памяти")
    f.unlink()
    return {"ok": True}


# ---------------------------------------------------------------- поиск

def search(q: str) -> list[dict]:
    q = (q or "").strip().lower()
    if len(q) < 2:
        return []
    st = station.root()
    targets: list[tuple[str, str, str, Path]] = []  # scope, id, rel, file
    for p in station.all_projects():
        base = Path(p["_dir"])
        for x in _tree(base, [""]):
            if x["path"].endswith((".md", ".txt", ".json")):
                targets.append(("project", p["id"], x["path"], base / x["path"]))
    for s in station.skills():
        d = Path(s["path"]).parent
        for x in _tree(d, [""]):
            targets.append(("skill", d.name, x["path"], d / x["path"]))
    for a in station.agents():
        targets.append(("agent", "", Path(a["path"]).name, Path(a["path"])))
    for x in core_files():
        targets.append(("core", "", x["path"], st / x["path"]))
    words = q.split()
    out = []
    for scope, ident, rel, f in targets:
        try:
            lines = f.read_text("utf-8", "replace").splitlines()
        except OSError:
            continue
        hits = 0
        for i, line in enumerate(lines, 1):
            low = line.lower()
            if all(w in low for w in words):
                out.append({"scope": scope, "id": ident, "path": rel, "line": i, "snippet": line.strip()[:200]})
                hits += 1
                if hits >= 3 or len(out) >= 80:
                    break
        if len(out) >= 80:
            break
    return out


# ---------------------------------------------------------------- запуск проверок и действий

def _python() -> str:
    exe = Path(sys.executable)
    con = exe.with_name("python.exe")
    return str(con if con.exists() else exe)


def start_job(argv: list[str], cwd: str, title: str) -> str:
    jid = uuid.uuid4().hex[:12]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", VAULT_AGENT="интерфейс")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env=env, creationflags=flags)
    job = {"title": title, "out": [], "done": False, "code": None, "started": time.time()}

    def pump():
        for raw in iter(proc.stdout.readline, b""):
            job["out"].append(raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n"))
        job["code"] = proc.wait()
        job["done"] = True

    threading.Thread(target=pump, daemon=True).start()
    with JOBS_LOCK:
        JOBS[jid] = job
        for old in sorted(JOBS, key=lambda k: JOBS[k]["started"])[:-30]:
            if JOBS[old]["done"]:
                del JOBS[old]
    return jid


def run(body: dict, err) -> dict:
    kind = body.get("kind")
    vault_py = str(core.APP_DIR / "vault.py")
    if kind == "sync":
        return {"job": start_job([_python(), vault_py, "sync"], str(station.root()), "Подключение скилов и агентов к Claude")}
    if kind == "init":  # новый проект: папка с кодом → библиотека в Базе (то же, что vault init)
        pid, folder = (body.get("id") or "").strip().lower(), (body.get("folder") or "").strip()
        if not station.ID_RE.match(pid):
            raise err(400, "код проекта: латиница в нижнем регистре, цифры, - и _")
        if not folder or not Path(folder).is_dir():
            raise err(400, "папка с кодом проекта не найдена")
        argv = [_python(), vault_py, "init", pid, "--path", folder]
        for k in ("title", "client"):
            if body.get(k):
                argv += [f"--{k}", body[k]]
        return {"job": start_job(argv, folder, f"Новый проект {pid}")}
    try:
        p = station.load_project(body.get("id", ""))
    except station.StationError as e:
        raise err(404, str(e))
    folder = p.get("folder") or str(station.root())
    if kind == "check":
        names = [n for n in (body.get("names") or []) if n in (p.get("checks") or {})]
        argv = [_python(), vault_py, "check", "-g", p["id"], *names]
        title = f"Проверки {p['id']}: " + (", ".join(names) or "все")
    elif kind == "do":
        name = body.get("name", "")
        if name not in (p.get("actions") or {}):
            raise err(400, f"нет действия {name}")
        dry = bool(body.get("dry"))
        if not dry and body.get("confirm") is not True:
            raise err(400, "настоящий запуск — только с подтверждением")
        argv = [_python(), vault_py, "do", "-g", p["id"], name, "--by", "интерфейс"] + (["--dry-run"] if dry else [])
        title = f"{'Пробный запуск' if dry else 'Запуск'}: {p['id']} · {name}"
    else:
        raise err(400, "неизвестная команда")
    return {"job": start_job(argv, folder, title)}


def job_state(jid: str, err) -> dict:
    job = JOBS.get(jid or "")
    if not job:
        raise err(404, "задача не найдена")
    return {"title": job["title"], "output": "".join(job["out"]), "done": job["done"], "code": job["code"]}


# ---------------------------------------------------------------- маршрутизация

def handle(path: str, body: dict, err, groups: dict) -> dict:
    sub = path[len("/api/station/"):]
    if sub == "overview":
        return overview(groups)
    if sub == "project":
        return project_detail(body.get("id", ""), groups, err)
    if sub == "core":
        return core_detail()
    if sub == "file/read":
        return read_file(body.get("scope", ""), body.get("id", ""), body.get("path", ""), err)
    if sub == "file/save":
        return save_file(body.get("scope", ""), body.get("id", ""), body.get("path", ""), body.get("text", ""),
                         body.get("hash"), err)
    if sub == "file/delete":
        return delete_file(body.get("scope", ""), body.get("id", ""), body.get("path", ""), err)
    if sub == "journal/add":
        try:
            p = station.core_entity() if body.get("id") == "core" else station.load_project(body.get("id", ""))
            station.note_add(p, body.get("text", ""), body.get("by") or "я")
        except station.StationError as e:
            raise err(400, str(e))
        return {"ok": True}
    if sub == "project/rename":
        try:
            return {"ok": True, "title": station.rename_project(body.get("id", ""), body.get("title", ""))["title"]}
        except station.StationError as e:
            raise err(400, str(e))
    if sub == "groups":  # группы в списке проектов: create / rename / delete / move
        try:
            with GROUPS_LOCK:  # сервер многопоточный: правки файла групп — по одной
                return {"groups": station.edit_groups(body.get("op", ""), body.get("name") or "", body.get("new") or "",
                                                      body.get("id") or "")}
        except station.StationError as e:
            raise err(400, str(e))
    if sub == "release":
        try:
            station.release(body.get("id", ""), force=True)
        except station.StationError as e:
            raise err(400, str(e))
        return {"ok": True}
    if sub == "new":
        return new_item(body.get("kind", ""), body.get("title", ""), body.get("description", ""), err)
    if sub == "search":
        return {"results": search(body.get("q", ""))}
    if sub == "run":
        return run(body, err)
    if sub == "job":
        return job_state(body.get("job", ""), err)
    raise err(404, "неизвестный запрос Базы")
