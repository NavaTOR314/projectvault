"""База: реестр проектов, библиотека знаний, ядро оркестраторов, контекст для нейросетей, проверки, действия, блокировки.

Знания о проектах — обычные файлы в projects/<id>/ (в git Базы), инструкции оркестраторов — в core/.
Отметки проверок, блокировки и состояние действий — в data/ (Claude их не читает и не пишет),
записывает их только сама База. Архитектура: docs/ARCHITECTURE.md.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import vault_core as core

ID_RE = core.GROUP_RE
# Сервер сейфа работает без консоли (pythonw): без этого флага каждый вызов git/php открывал бы окно терминала
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_RU = {"mon": "пн", "tue": "вт", "wed": "ср", "thu": "чт", "fri": "пт", "sat": "сб", "sun": "вс"}
LOCK_STALE_HOURS = 8


class StationError(Exception):
    pass


# ---------------------------------------------------------------- пути

def root() -> Path:
    return Path(os.environ.get("VAULT_STATION") or core.APP_DIR)


def projects_dir() -> Path:
    return root() / "projects"


def core_dir() -> Path:
    """Ядро: роль оркестратора, общие правила, журнал, заметки и память Базы."""
    return root() / "core"


def core_entity() -> dict:
    """Ядро как «проект» для функций журнала (note_add, journal_entries, next_items)."""
    return {"id": "core", "title": "Ядро", "_dir": str(core_dir())}


def project_dir(pid: str) -> Path:
    return projects_dir() / pid


def _state_dir(kind: str) -> Path:
    d = core.data_dir() / kind
    d.mkdir(exist_ok=True)
    return d


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


# ---------------------------------------------------------------- реестр

def load_project(pid: str) -> dict:
    f = project_dir(pid) / "project.json"
    if not f.is_file():
        raise StationError(f"нет проекта «{pid}» в Базе. Список: vault projects")
    try:
        p = json.loads(f.read_text("utf-8"))
    except ValueError as e:
        raise StationError(f"{f} повреждён: {e}") from e
    p.setdefault("id", pid)
    p["_dir"] = str(project_dir(pid))
    return p


def all_projects() -> list[dict]:
    out = []
    if projects_dir().is_dir():
        for f in sorted(projects_dir().glob("*/project.json")):
            try:
                out.append(load_project(f.parent.name))
            except StationError:
                continue
    return out


def project_for_path(path: str | Path) -> dict | None:
    """Проект, папке которого принадлежит path (самое длинное совпадение)."""
    here = _norm(Path(path).resolve())
    best, best_len = None, -1
    for p in all_projects():
        folder = p.get("folder")
        if not folder:
            continue
        f = _norm(folder)
        if (here == f or here.startswith(f + os.sep)) and len(f) > best_len:
            best, best_len = p, len(f)
    return best


def in_station(path: str | Path) -> bool:
    here, st = _norm(Path(path).resolve()), _norm(root())
    return here == st or here.startswith(st + os.sep)


def save_project(p: dict) -> None:
    data = {k: v for k, v in p.items() if not k.startswith("_")}
    d = project_dir(p["id"])
    d.mkdir(parents=True, exist_ok=True)
    (d / "project.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def create_project(pid: str, folder: str, title: str = "", client: str = "", vault_group: str | None = None) -> dict:
    if not ID_RE.match(pid):
        raise StationError("код проекта: латиница в нижнем регистре, цифры, - и _")
    if pid == "core":
        raise StationError("код «core» занят ядром Базы — выберите другой")
    d = project_dir(pid)
    if (d / "project.json").exists():
        p = load_project(pid)
        if folder and _norm(p.get("folder", "")) != _norm(folder):
            p["folder"] = folder
            save_project(p)
        return p
    p = {"id": pid, "title": title or pid, "client": client, "status": "active", "folder": folder,
         "repo": "", "vault_group": vault_group or pid, "checks": {}, "actions": {}, "guard": {}}
    save_project(p)
    for name in ("notes", "memory", "actions"):
        (d / name).mkdir(exist_ok=True)
    (d / "README.md").write_text(f"# {p['title']}\n\nОписание проекта: что это, для кого, стек, где что лежит.\n", "utf-8")
    (d / "rules.md").write_text("# Правила проекта\n\n- \n", "utf-8")
    (d / "journal.md").write_text(f"# Журнал: {p['title']}\n", "utf-8")
    return load_project(pid)


# ---------------------------------------------------------------- журнал

def now() -> _dt.datetime:
    fake = os.environ.get("VAULT_NOW")  # для тестов: «2026-11-25T19:40»
    return _dt.datetime.fromisoformat(fake) if fake else _dt.datetime.now().replace(microsecond=0)


def note_add(p: dict, text: str, by: str = "") -> None:
    text = text.strip()
    if not text:
        raise StationError("пустая запись")
    f = Path(p["_dir"]) / "journal.md"
    head = f"\n## {now():%Y-%m-%d %H:%M}" + (f" · {by}" if by else "") + "\n"
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(head + text + "\n")


def journal_entries(p: dict) -> list[dict]:
    """Записи журнала, новые сверху: {at, by, text}."""
    f = Path(p["_dir"]) / "journal.md"
    if not f.is_file():
        return []
    out = []
    for part in re.split(r"(?m)^(?=## \d{4}-\d{2}-\d{2})", f.read_text("utf-8")):
        if not part.startswith("## "):
            continue
        head, _, body = part.partition("\n")
        m = re.match(r"## (\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)(?:\s*·\s*(.+))?", head.strip())
        out.append({"at": m[1] if m else head[3:].strip(), "by": (m[2] or "").strip() if m else "", "text": body.strip()})
    return list(reversed(out))


def next_items(p: dict) -> list[str]:
    """Открытые пункты из последней записи журнала с разделом «Дальше»."""
    for e in journal_entries(p):
        m = re.search(r"\*\*Дальше:?\*\*:?\s*\n((?:\s*[-*] .+\n?)+)", e["text"])
        if m:
            return [re.sub(r"^\s*[-*]\s+", "", ln).strip() for ln in m.group(1).splitlines() if ln.strip()]
    return []


def journal_tail(p: dict, n: int = 10) -> str:
    f = Path(p["_dir"]) / "journal.md"
    if not f.is_file():
        return ""
    parts = re.split(r"(?m)^(?=## \d{4}-\d{2}-\d{2})", f.read_text("utf-8"))
    entries = [x.strip() for x in parts if x.startswith("## ")]
    return "\n\n".join(entries[-n:])


# ---------------------------------------------------------------- git

def git(folder: str, *args: str) -> tuple[int, str]:
    try:
        r = subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", check=False, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return r.returncode, r.stdout.strip()
    except OSError as e:
        return 1, str(e)


def code_state(folder: str) -> dict:
    """Коммит и чистота рабочей папки — одним вызовом git (каждый вызов на Windows ~0,1 с)."""
    code, out = git(folder, "status", "--porcelain=v2", "--branch")
    if code != 0:
        return {"commit": None, "clean": False, "git": False}
    head, dirty = None, []
    for line in out.splitlines():
        if line.startswith("# branch.oid "):
            head = line.split()[-1]
        elif not line.startswith("#"):
            dirty.append(line.split()[-1] if line[0] in "12?u" else line)
    if not head or head == "(initial)":
        return {"commit": None, "clean": False, "git": True, "dirty": dirty[:10]}
    return {"commit": head, "clean": not dirty, "git": True, "dirty": dirty[:10]}


# ---------------------------------------------------------------- проверки и отметки

def _stamps_file(pid: str) -> Path:
    return _state_dir("stamps") / f"{pid}.json"


def load_stamps(pid: str) -> dict:
    try:
        return json.loads(_stamps_file(pid).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _cmd_hash(cmd: str) -> str:
    return hashlib.sha256(cmd.encode("utf-8")).hexdigest()[:16]


def run_check(p: dict, name: str) -> tuple[bool, str]:
    """Запустить проверку. Отметка ставится только при успехе на чистом дереве."""
    checks = p.get("checks") or {}
    if name not in checks:
        raise StationError(f"нет проверки «{name}». Есть: {', '.join(checks) or '—'}")
    cmd = checks[name]
    folder = p["folder"]
    before = code_state(folder)
    r = subprocess.run(cmd, shell=True, cwd=folder, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
    after = code_state(folder)
    stamps = load_stamps(p["id"])
    ok = r.returncode == 0
    note = ""
    if ok and before["clean"] and after["clean"] and before["commit"] == after["commit"]:
        stamps[name] = {"commit": after["commit"], "cmd": _cmd_hash(cmd), "at": now().isoformat()}
        _stamps_file(p["id"]).write_text(json.dumps(stamps, ensure_ascii=False, indent=1), "utf-8")
    elif ok:
        note = "(проверка прошла, но в папке есть незакоммиченные изменения — отметка не ставится: закоммитьте и повторите)"
    else:
        stamps.pop(name, None)
        _stamps_file(p["id"]).write_text(json.dumps(stamps, ensure_ascii=False, indent=1), "utf-8")
    return ok, (tail + ("\n" + note if note else "")).strip()


def stamp_valid(p: dict, name: str, commit: str | None) -> bool:
    s = load_stamps(p["id"]).get(name)
    cmd = (p.get("checks") or {}).get(name)
    return bool(s and commit and cmd and s.get("commit") == commit and s.get("cmd") == _cmd_hash(cmd))


# ---------------------------------------------------------------- блокировки

def _lock_file(pid: str) -> Path:
    return _state_dir("locks") / f"{pid}.json"


def get_lock(pid: str) -> dict | None:
    try:
        lk = json.loads(_lock_file(pid).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    age = now() - _dt.datetime.fromisoformat(lk["at"])
    lk["stale"] = age.total_seconds() > LOCK_STALE_HOURS * 3600
    return lk


def claim(pid: str, by: str, task: str = "") -> dict:
    if not by.strip():
        raise StationError("укажите, кто занимает проект: --by \"claude: починить форму\"")
    lk = get_lock(pid)
    if lk and not lk["stale"] and lk["by"] != by:
        raise StationError(f"проект занят: {lk['by']} (с {lk['at'][:16].replace('T', ' ')}). "
                           "Дождитесь отчёта или договоритесь; освободить: vault release --force")
    data = {"by": by, "task": task, "at": now().isoformat()}
    _lock_file(pid).write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    return data


def release(pid: str, by: str = "", force: bool = False) -> bool:
    lk = get_lock(pid)
    if not lk:
        return False
    if not force and by and lk["by"] != by and not lk["stale"]:
        raise StationError(f"проект занят другим ({lk['by']}); освободить чужую блокировку: --force")
    _lock_file(pid).unlink(missing_ok=True)
    return True


# ---------------------------------------------------------------- действия и ограничители

def _parse_hours(spec: str) -> tuple[_dt.time, _dt.time]:
    m = re.fullmatch(r"\s*(\d{1,2}):?(\d{2})?\s*-\s*(\d{1,2}):?(\d{2})?\s*", spec)
    if not m:
        raise StationError(f"неверный формат часов «{spec}» (нужно 12:00-17:00)")
    a = _dt.time(int(m[1]), int(m[2] or 0))
    b = _dt.time(int(m[3]), int(m[4] or 0))
    return a, b


def _in_hours(t: _dt.time, spec: str) -> bool:
    a, b = _parse_hours(spec)
    return a <= t < b if a <= b else (t >= a or t < b)  # окно через полночь: 22:00-02:00


def _state_file(pid: str) -> Path:
    return _state_dir("state") / f"{pid}.json"


def load_state(pid: str) -> dict:
    try:
        return json.loads(_state_file(pid).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def record_action(pid: str, action: str, commit: str | None, by: str) -> None:
    st = load_state(pid)
    st.setdefault("actions", {})[action] = {"commit": commit, "at": now().isoformat(), "by": by}
    _state_file(pid).write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")


def gate_failures(p: dict, action: str, by: str = "", state: dict | None = None) -> list[str]:
    """Что мешает выполнить действие. Каждая строка — причина и маршрут."""
    acts = p.get("actions") or {}
    if action not in acts:
        raise StationError(f"нет действия «{action}» у проекта {p['id']}. Есть: {', '.join(acts) or '—'}")
    cfg = acts[action]
    fails = []
    if p.get("status", "active") != "active":
        fails.append(f"проект в статусе «{p.get('status')}» — действия выключены")
    lk = get_lock(p["id"])
    if lk and not lk["stale"] and by and lk["by"] != by:
        fails.append(f"проект занят: {lk['by']} → дождитесь его отчёта (vault projects)")
    t = now()
    if cfg.get("days"):
        days = [d.lower()[:3] for d in cfg["days"]]
        if DAY_KEYS[t.weekday()] not in days:
            allowed = ", ".join(DAY_RU.get(d, d) for d in days)
            fails.append(f"сегодня {DAY_RU[DAY_KEYS[t.weekday()]]}, а «{action}» разрешено в: {allowed} → отложите")
    if cfg.get("hours") and not _in_hours(t.time(), cfg["hours"]):
        fails.append(f"сейчас {t:%H:%M}, а «{action}» разрешено с {cfg['hours'].replace('-', ' до ')} → вернитесь позже")
    needs_git = cfg.get("clean") or cfg.get("requires")
    st = (state or code_state(p["folder"])) if needs_git else {}
    if needs_git and not st.get("git"):
        fails.append(f"папка {p['folder']} — не git-репозиторий")
    else:
        if cfg.get("clean") and not st.get("clean"):
            fails.append("в папке проекта есть незакоммиченные изменения → закоммитьте их или уберите: "
                         + ", ".join(x.strip() for x in st.get("dirty", [])[:5]))
        for chk in cfg.get("requires") or []:
            if not stamp_valid(p, chk, st.get("commit")):
                fails.append(f"проверка «{chk}» не пройдена для коммита {str(st.get('commit'))[:7]} → выполните: vault check {chk}")
    return fails


def action_script(p: dict, action: str) -> Path:
    run = (p["actions"][action] or {}).get("run")
    if not run:
        raise StationError(f"у действия «{action}» не указан сценарий (run)")
    s = (Path(p["_dir"]) / "actions" / run).resolve()
    if not str(s).startswith(str((Path(p["_dir"]) / "actions").resolve())) or not s.is_file():
        raise StationError(f"нет сценария {s}")
    return s


# ---------------------------------------------------------------- скилы и агенты

def _frontmatter(text: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    out = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _title(text: str, fallback: str) -> str:
    """Короткое человеческое название — первый заголовок «# …» после шапки."""
    body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.S)
    m = re.search(r"(?m)^#\s+(.+)$", body)
    return m.group(1).strip() if m else fallback


def skills() -> list[dict]:
    res = []
    for f in sorted((root() / "skills").glob("*/SKILL.md")):
        text = f.read_text("utf-8")
        fm = _frontmatter(text)
        name = fm.get("name", f.parent.name)
        res.append({"name": name, "title": _title(text, name), "description": fm.get("description", ""), "path": str(f)})
    return res


def agents() -> list[dict]:
    res = []
    for f in sorted((root() / "agents").glob("*.md")):
        text = f.read_text("utf-8")
        fm = _frontmatter(text)
        name = fm.get("name", f.stem)
        res.append({"name": name, "title": _title(text, name), "description": fm.get("description", ""), "path": str(f)})
    return res


# ---------------------------------------------------------------- контекст

def _read(path: Path, limit: int) -> str:
    if not path.is_file():
        return ""
    t = path.read_text("utf-8").strip()
    return t if len(t) <= limit else t[:limit] + "\n…(обрезано, полный текст: " + str(path) + ")"


# Лимиты строк для инструкций, которые нейросеть читает каждую сессию (идея Фрэнка из axleapp, 27.11.2026):
# длинное — в журнал или в правило модуля, которое читается по требованию
LIMITS = {"project_rules": 60, "project_readme": 40, "module_rule": 150, "core_rules": 80, "orchestrator": 120}


def _paths_list(text: str) -> list[str]:
    """`paths:` из шапки правила — списком строк «  - путь» или через запятую в одной строке."""
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return []
    lines, res, inside = m.group(1).splitlines(), [], False
    for line in lines:
        if re.match(r"^paths\s*:", line):
            rest = line.split(":", 1)[1].strip()
            if rest:
                return [x.strip().strip('"').strip("'") for x in rest.strip("[]").split(",") if x.strip()]
            inside = True
        elif inside and re.match(r"^\s+-\s*", line):
            res.append(re.sub(r"^\s+-\s*", "", line).strip().strip('"').strip("'"))
        elif inside:
            break
    return res


def module_rules(p: dict) -> list[dict]:
    """Правила модулей проекта: projects/<id>/rules/*.md с `paths:` — читаются, только когда трогают эти пути."""
    res = []
    for f in sorted((Path(p["_dir"]) / "rules").glob("*.md")):
        text = f.read_text("utf-8")
        fm = _frontmatter(text)
        res.append({"name": f.stem, "description": fm.get("description", "") or _title(text, f.stem),
                    "paths": _paths_list(text), "path": str(f), "lines": len(text.splitlines())})
    return res


def _lines(path: Path) -> int:
    return len(path.read_text("utf-8").splitlines()) if path.is_file() else 0


def overload(p: dict | None = None) -> list[str]:
    """Инструкции длиннее лимита — нейросеть тратит на них контекст каждую сессию."""
    items = []
    if p:
        d = Path(p["_dir"])
        items += [(d / "rules.md", LIMITS["project_rules"]), (d / "README.md", LIMITS["project_readme"])]
        items += [(Path(r["path"]), LIMITS["module_rule"]) for r in module_rules(p)]
    else:
        items += [(core_dir() / "rules.md", LIMITS["core_rules"]), (core_dir() / "orchestrator.md", LIMITS["orchestrator"])]
    return [f"{f}: {_lines(f)} строк при лимите {lim}" for f, lim in items if _lines(f) > lim]


def _overload_block(p: dict | None = None) -> list[str]:
    over = overload(p)
    if not over:
        return []
    return ["", "## Перегруз инструкций (сократи: устаревшее — в журнал, модульное — в rules/<модуль>.md с paths:)"] + \
           [f"- {x}" for x in over]


def _skills_block() -> list[str]:
    sk, ag = skills(), agents()
    out = []
    if sk:
        out += ["## Скилы Базы (прочитай SKILL.md, когда задача подходит)"]
        out += [f"- {s['name']} — {s['description']}  ({s['path']})" for s in sk]
    if ag:
        out += ["", "## Агенты (роли) Базы"]
        out += [f"- {a['name']} — {a['description']}  ({a['path']})" for a in ag]
    return out


def project_context(p: dict) -> str:
    d = Path(p["_dir"])
    lk = get_lock(p["id"])
    st = load_state(p["id"]).get("actions", {})
    lines = [
        f"# Проект Базы: {p.get('title', p['id'])} ({p['id']})",
        f"Клиент: {p.get('client') or '—'} · статус: {p.get('status', 'active')} · папка кода: {p.get('folder')}",
        f"Репозиторий: {p.get('repo') or '—'} · доступы в сейфе: группа «{p.get('vault_group', p['id'])}» (названия: vault list)",
        f"Библиотека проекта (заметки, решения, журнал — ТОЛЬКО здесь, не в папке кода): {d}",
    ]
    if lk:
        lines.append(f"Проект занят: {lk['by']}" + (f" — {lk['task']}" if lk.get("task") else "")
                     + (" (блокировка устарела)" if lk["stale"] else ""))
    desc = _read(d / "README.md", 4000)
    rules = _read(d / "rules.md", 3000)
    if desc:
        lines += ["", "## Описание", desc]
    if rules:
        lines += ["", "## Правила проекта", rules]
    mr = module_rules(p)
    if mr:
        lines += ["", "## Правила модулей (прочитай файл, прежде чем трогать эти пути)"]
        lines += [f"- {r['name']} — {r['description']} · пути: {', '.join(r['paths']) or 'не указаны'}  ({r['path']})"
                  for r in mr]
    lines += _overload_block(p)
    checks = p.get("checks") or {}
    acts = p.get("actions") or {}
    if checks or acts:
        lines += ["", "## Проверки и действия (выполняются только через Базу)"]
        for k, v in checks.items():
            lines.append(f"- проверка `{k}`: {v}  → vault check {k}")
        for k, v in acts.items():
            cond = []
            if v.get("requires"):
                cond.append("нужны проверки " + ", ".join(v["requires"]) + " для текущего коммита")
            if v.get("clean"):
                cond.append("без незакоммиченных изменений")
            if v.get("hours"):
                cond.append("только " + v["hours"])
            if v.get("days"):
                cond.append("дни: " + ", ".join(DAY_RU.get(x, x) for x in v["days"]))
            last = st.get(k)
            lines.append(f"- действие `{k}` — {v.get('description', '')}; условия: {'; '.join(cond) or 'нет'}"
                         + (f"; последний раз: {last['at'][:16].replace('T', ' ')}, коммит {str(last['commit'])[:7]}" if last else "")
                         + f"  → vault do {k}")
    guard = p.get("guard") or {}
    if guard.get("secrets"):
        lines.append(f"- доступы {', '.join(guard['secrets'])} выдаются только через: {', '.join('vault ' + x for x in guard.get('allow', ['do']))}")
    jt = journal_tail(p, 8)
    if jt:
        lines += ["", "## Последние записи журнала", jt]
    lines += ["", "## Как работать",
              "- Секреты: только `vault run/ssh/render/do`, значения не выводить. Не хватает доступа — попросить пользователя добавить его в сейф.",
              "- Перед выкладкой: `vault check`, затем `vault do <действие>`; отказ объясняет, что сделать.",
              "- В папку кода не класть заметки, отчёты, инструкции для нейросетей: заказчик получает только код и README.",
              f"- В конце работы: `vault note \"что сделано, что не проверено\" --by <кто>`; если занимал проект — `vault release`."]
    sb = _skills_block()
    if sb:
        lines += [""] + sb
    return "\n".join(lines)


def station_context() -> str:
    """Контекст оркестратора: роль из ядра, проекты, что дальше по самой Базе, скилы и агенты."""
    lines = ["# База — точка входа (оркестратор)",
             f"Папка Базы: {root()}. Ядро (роль, общие правила, журнал, память): core/. Архитектура: docs/ARCHITECTURE.md.",
             "", "## Проекты"]
    ps = all_projects()
    if not ps:
        lines.append("— пока нет (vault init <код> в папке проекта)")
    for p in ps:
        lk = get_lock(p["id"])
        last = load_state(p["id"]).get("actions", {})
        busy = f" · занят: {lk['by']}" if lk and not lk["stale"] else ""
        dep = ""
        if last:
            k, v = max(last.items(), key=lambda kv: kv[1]["at"])
            dep = f" · последнее действие: {k} {v['at'][:10]}"
        lines.append(f"- {p['id']} — {p.get('title', '')} [{p.get('status', 'active')}] · {p.get('folder')}{busy}{dep}")
    role = _read(core_dir() / "orchestrator.md", 6000)
    if role:
        lines += ["", re.sub(r"(?m)^(#+) ", r"#\1 ", role)]  # заголовки роли — на уровень ниже
    nxt = next_items(core_entity())
    if nxt:
        lines += ["", "## Дальше по самой Базе (журнал ядра)"] + [f"- {x}" for x in nxt]
    lines += _overload_block()
    sb = _skills_block()
    if sb:
        lines += [""] + sb
    return "\n".join(lines)


# ---------------------------------------------------------------- общие правила → глобальные инструкции нейросетей

RULES_BEGIN, RULES_END = "<!-- station:begin -->", "<!-- station:end -->"


def rules_block() -> str:
    text = _read(core_dir() / "rules.md", 20000) or "# Общие правила Базы\n\nВыполни `vault context` в начале работы."
    return (f"{RULES_BEGIN}\n<!-- источник: {core_dir() / 'rules.md'}; правьте там, этот блок перезаписывается -->\n"
            f"{text}\n{RULES_END}\n")


def write_marked(path: Path, block: str) -> None:
    """Вписать блок между метками (или в конец), не трогая остальной текст файла."""
    text = path.read_text("utf-8") if path.exists() else ""
    if RULES_BEGIN in text and RULES_END in text:
        text = text[:text.index(RULES_BEGIN)] + block.strip() + text[text.index(RULES_END) + len(RULES_END):]
    else:
        text = (text.rstrip() + "\n\n" if text.strip() else "") + block
    path.write_text(text, "utf-8")


def sync_rules(home: Path | None = None) -> list[str]:
    """Общие правила ядра → глобальные инструкции Claude, Codex, Gemini (только у установленных)."""
    home = home or Path.home()
    block, done = rules_block(), []
    for tool, fname in ((".claude", "CLAUDE.md"), (".codex", "AGENTS.md"), (".gemini", "GEMINI.md")):
        d = home / tool
        if d.is_dir():
            write_marked(d / fname, block)
            done.append(str(d / fname))
    return done


def context_for(path: str | Path) -> tuple[str, dict | None]:
    p = project_for_path(path)
    if p:
        return project_context(p), p
    if in_station(path):
        return station_context(), None
    return "", None
