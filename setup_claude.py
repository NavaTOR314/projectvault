"""Подключает защиту ProjectVault к Claude Code (глобально для пользователя).

* ~/.claude/settings.json — хук PreToolUse (claude_hook.py) и запрет чтения папки сейфа;
* ~/.claude/CLAUDE.md — правила работы с секретами для всех сессий (общие правила Базы — отдельным блоком из core/rules.md).
Повторный запуск безопасен: ничего не дублируется, перед изменением делается копия.
"""
import json
import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent
CLAUDE = Path.home() / ".claude"
MARK_BEGIN = "<!-- ProjectVault:begin -->"
MARK_END = "<!-- ProjectVault:end -->"
MATCHER = "Read|Edit|Write|MultiEdit|NotebookEdit|Grep|Glob|Bash|PowerShell"

RULES = f"""{MARK_BEGIN}
# Секреты клиентов — только через сейф Базы (команда `vault`)

На этом компьютере все доступы (API-ключи, пароли, токены, SSH-ключи) хранятся в зашифрованном
сейфе Базы. Ты видишь только их названия и открытые поля (логин, хост), значения — никогда.

- Никогда не проси пользователя вставлять пароли, токены, ключи в чат. Если пользователь всё же
  прислал секрет — не используй его, предупреди, что секрет нужно перевыпустить, и предложи
  добавить новый в сейф.
- Нужен доступ, которого нет — попроси добавить его в сейф Базы (`vault ui` открывает
  интерфейс): назови раздел, проект, НАЗВАНИЕ (A-Z, _) и тип.
- `vault list` — проекты и названия доступов; `vault list -g <проект>` — переменные проекта.
- `vault run -g <проект> -- <команда>` — запуск с доступами в переменных окружения
  (вывод маскируется). В PowerShell переменная читается как `$env:ИМЯ`, в bash — `$ИМЯ`.
- `vault render -g <проект> шаблон файл` — конфиг из шаблона с `{{{{ИМЯ}}}}`; результат не читай.
- `vault ssh -g <проект> СЕРВЕР -- <команда>`, `vault push ... --server СЕРВЕР --to /путь`.
- `vault pipe -g <проект> ИМЯ -- <команда>` — значение в stdin (например, `gh secret set`).
- `vault gen -g <проект> ИМЯ [-- команда]` — новый случайный пароль/токен, который никто не видит.
- `vault init <проект>` — подготовить папку проекта (.gitignore, проверка коммитов, правила).
- MCP-сервер с токеном: `claude mcp add <имя> -- cmd /c vault run -g <агент> -- npx -y <пакет>`.
- Не выводи значения секретов (echo/print/env/Get-ChildItem env:) и не обходи маскирование.
  Если сейф заблокирован — попроси пользователя открыть его, не пытайся обойти.
{MARK_END}
"""


def backup(p: Path):
    if p.exists():
        shutil.copy2(p, p.with_name(p.name + ".before-projectvault"))


def setup_settings(python: str):
    sf = CLAUDE / "settings.json"
    data = {}
    if sf.exists():
        try:
            data = json.loads(sf.read_text("utf-8"))
        except ValueError:
            print(f"! {sf} содержит ошибку JSON — исправьте файл и запустите установку снова")
            sys.exit(1)
    # Программа и аргументы раздельно: хук запускается без оболочки (не зависит от Git Bash / PowerShell).
    # onFailure=block: если хук сломался, действие блокируется, а не пропускается.
    hook = {"type": "command", "command": python, "args": [str(APP / "claude_hook.py")],
            "onFailure": "block", "timeout": 10}
    pre = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
    found = False
    for entry in pre:
        hooks = entry.get("hooks", [])
        for i, hk in enumerate(hooks):
            text = hk.get("command", "") + " ".join(hk.get("args", []))
            if "claude_hook.py" in text and "ProjectVault" in text:
                hooks[i] = hook
                entry["matcher"] = MATCHER
                found = True
    if not found:
        pre.append({"matcher": MATCHER, "hooks": [hook]})
    # SessionStart: контекст проекта при входе в папку проекта (или контекст оркестратора в папке Базы)
    ctx = {"type": "command", "command": python, "args": [str(APP / "vault.py"), "context", "--hook"], "timeout": 15}
    ss = data["hooks"].setdefault("SessionStart", [])
    found = False
    for entry in ss:
        for i, hk in enumerate(entry.get("hooks", [])):
            text = hk.get("command", "") + " ".join(hk.get("args", []))
            if "vault.py" in text and "context" in text:
                entry["hooks"][i] = ctx
                entry["matcher"] = "startup|clear|compact"
                found = True
    if not found:
        ss.append({"matcher": "startup|clear|compact", "hooks": [ctx]})
    # UserPromptSubmit: «контекст» / «сбросим контекст» → перед очисткой сессии ретроспектива (скил session-retro)
    rt = {"type": "command", "command": python, "args": [str(APP / "vault.py"), "context", "--prompt-hook"], "timeout": 10}
    ups = data["hooks"].setdefault("UserPromptSubmit", [])
    found = False
    for entry in ups:
        for i, hk in enumerate(entry.get("hooks", [])):
            text = hk.get("command", "") + " ".join(hk.get("args", []))
            if "vault.py" in text and "--prompt-hook" in text:
                entry["hooks"][i] = rt
                found = True
    if not found:
        ups.append({"hooks": [rt]})
    # Stop: 5+ сообщений пользователя без сводки в Базе → попросить Claude записать её (страховка сводок разговоров)
    sh = {"type": "command", "command": python, "args": [str(APP / "vault.py"), "context", "--stop-hook"], "timeout": 10}
    stop = data["hooks"].setdefault("Stop", [])
    found = False
    for entry in stop:
        for i, hk in enumerate(entry.get("hooks", [])):
            text = hk.get("command", "") + " ".join(hk.get("args", []))
            if "vault.py" in text and "--stop-hook" in text:
                entry["hooks"][i] = sh
                found = True
    if not found:
        stop.append({"hooks": [sh]})
    deny =data.setdefault("permissions", {}).setdefault("deny", [])
    data_rule = "Read(" + (APP / "data").as_posix() + "/**)"
    for rule in ("Read(~/AppData/Local/ProjectVault/**)", data_rule):
        if rule not in deny:
            deny.append(rule)
    backup(sf)
    CLAUDE.mkdir(exist_ok=True)
    sf.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"  {sf}: хук защиты и запрет чтения папки сейфа")


def setup_claude_md():
    md = CLAUDE / "CLAUDE.md"
    text = md.read_text("utf-8") if md.exists() else ""
    if MARK_BEGIN in text and MARK_END in text:
        start = text.index(MARK_BEGIN)
        end = text.index(MARK_END) + len(MARK_END)
        text = text[:start] + RULES.strip() + text[end:]
    else:
        text = (text.rstrip() + "\n\n" if text.strip() else "") + RULES
    backup(md)
    md.write_text(text, "utf-8")
    print(f"  {md}: правила работы с секретами для Claude")


if __name__ == "__main__":
    setup_settings(sys.argv[1] if len(sys.argv) > 1 else sys.executable)
    setup_claude_md()
    sys.path.insert(0, str(APP))
    import station  # noqa: E402 — общие правила ядра (core/rules.md) → ~/.claude/CLAUDE.md, Codex, Gemini
    for f in station.sync_rules():
        print(f"  {f}: общие правила Базы")
