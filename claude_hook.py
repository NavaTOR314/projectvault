"""Хук Claude Code (PreToolUse): не даёт Claude читать файлы с секретами.

Блокирует:
  * папку данных сейфа (<папка программы>\\data и старые места) — и через Read, и в командах;
  * файлы, собранные командой vault render (список в protected.json);
  * .env / .env.* (кроме .env.tpl и .env.example), *.pem, *.key, *.p12, *.pfx.

Код выхода 2 = отказ, текст из stderr получает Claude.
При любой внутренней ошибке хук пропускает действие (не ломает работу).
"""
import json
import os
import re
import sys

DATA_DIR = os.environ.get("VAULT_HOME") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
# Старые места данных (до 25.11.2026) — тоже закрыты: там могут лежать копии сейфа
_LOCAL = os.environ.get("LOCALAPPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Local"))
EXTRA_DIRS = [os.path.join(_LOCAL, "ProjectVault"), os.path.join(os.path.expanduser("~"), "ProjectVault-Data")]

SECRET_FILE = re.compile(r"(^|[\\/])(\.env(\.(?!tpl$|example$|sample$)[\w.-]+)?|[^\\/]+\.(pem|key|p12|pfx))$", re.I)
CMD_SECRET_FILE = re.compile(
    r"""(?:^|[\s'"=(<>|;&\\/])(\.env(?:\.(?!tpl\b|example\b|sample\b)[\w-]+)?|[\w.-]+\.(?:pem|p12|pfx)|[\w.-]+\.key)(?=$|[\s'")|;&>])""",
    re.I)
VAULT_SAFE = re.compile(r"^\s*(?:&\s*)?['\"]?(?:[^\s'\"]*[\\/])?vault(?:\.cmd|\.py)?['\"]?\s+(render|protect|init|scan|list|status|ui|push)\b", re.I)

MSG = ("ProjectVault: доступ к файлу с секретами заблокирован ({what}). "
       "Не читай секреты напрямую: используй `vault list` (названия), `vault run -- <команда>`, "
       "`vault render`, `vault ssh`. Если не хватает доступа — попроси пользователя добавить его в сейф Базы (vault ui).")


def norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def load_protected():
    try:
        with open(os.path.join(DATA_DIR, "protected.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


STATION = os.path.dirname(os.path.abspath(__file__))
# Правила проектов Базы: карточка (условия действий, охрана доступов) и сценарии действий
POLICY_RE = re.compile(r"[\\/]projects[\\/][^\\/]+[\\/](project\.json$|actions([\\/]|$))", re.I)
POLICY_CMD_RE = re.compile(r"project\.json|[\\/]actions[\\/]", re.I)


def is_policy(full: str) -> bool:
    st = norm(STATION)
    return (full == st or full.startswith(st + os.sep)) and bool(POLICY_RE.search(full))


def ask(what: str):
    """Не запрещать, а спросить человека: правила проекта меняются только с его согласия."""
    sys.stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask",
        "permissionDecisionReason": f"База: изменение правил проекта ({what}) — только с подтверждением пользователя"}}) + "\n")
    sys.stdout.flush()
    sys.exit(0)


def block(what: str):
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    print(MSG.format(what=what), file=sys.stderr)
    sys.exit(2)


def check_path(path: str, cwd: str, protected):
    if not path:
        return
    full = norm(path if os.path.isabs(path) else os.path.join(cwd, path))
    for d in [DATA_DIR] + EXTRA_DIRS:
        dd = norm(d)
        if full == dd or full.startswith(dd + os.sep):
            block("папка данных сейфа")
    if re.search(r"[\\/]localcache[\\/]local[\\/]projectvault([\\/]|$)", full, re.I):
        block("папка данных сейфа")
    for item in protected:
        p = norm(item["path"])
        if full == p or (item.get("dir") and full.startswith(p + os.sep)):  # закрытая папка — и всё внутри неё
            block(os.path.basename(item["path"]))
    if SECRET_FILE.search(full):
        block(os.path.basename(full))


def check_command(cmd: str, cwd: str, protected):
    low = cmd.lower().replace("/", "\\")
    markers = [norm(d).lower() for d in [DATA_DIR] + EXTRA_DIRS] + [
        "appdata\\local\\projectvault", "localappdata\\projectvault", "localappdata%\\projectvault",
        "localcache\\local\\projectvault", "projectvault\\data", "projectvault-data"]
    if any(m in low for m in markers):
        block("папка данных сейфа")
    if VAULT_SAFE.match(cmd):
        return
    cwd_n = norm(cwd).lower()
    for item in protected:
        p = norm(item["path"]).lower()
        if p in low:
            block(os.path.basename(item["path"]))
        root = norm(item.get("root") or os.path.dirname(item["path"])).lower()
        if cwd_n == root or cwd_n.startswith(root + os.sep):
            rel = os.path.relpath(p, cwd_n) if p.startswith(cwd_n) else None
            base = os.path.basename(p)
            if item.get("dir"):  # имя папки короткое («secrets») — только целым словом пути, не подстрокой
                edge = r"(^|[\s'\"\\=])"
                tail = r"($|[\\\s'\";|)])"
                if (rel and re.search(edge + re.escape(rel) + tail, low)) or re.search(edge + re.escape(base) + tail, low):
                    block(base)
                continue
            if (rel and rel in low) or re.search(r"(^|[\s'\"\\=])" + re.escape(base) + r"($|[\s'\";|)])", low):
                block(os.path.basename(item["path"]))
    m = CMD_SECRET_FILE.search(cmd)
    if m:
        block(m.group(1))


def main():
    try:  # JSON от Claude — в UTF-8, независимо от кодировки консоли Windows
        raw = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode()
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        return
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    protected = load_protected()
    if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        fp = ti.get("notebook_path" if tool == "NotebookEdit" else "file_path", "")
        check_path(fp, cwd, protected)
        if tool != "Read" and fp:
            full = norm(fp if os.path.isabs(fp) else os.path.join(cwd, fp))
            if is_policy(full):
                ask(os.path.basename(full))
    elif tool in ("Grep", "Glob"):
        check_path(ti.get("path", ""), cwd, protected)
        pat = (ti.get("glob") or "") + " " + (ti.get("pattern") if tool == "Glob" else "")
        if re.search(r"\.env\b(?!\.tpl|\.example)|\.(pem|key|p12|pfx)\b", pat, re.I) and tool == "Grep":
            block(pat.strip())
    elif tool in ("Bash", "PowerShell"):
        cmd = ti.get("command", "")
        check_command(cmd, cwd, protected)
        st = norm(STATION)
        in_st = norm(cwd) == st or norm(cwd).startswith(st + os.sep) or st.lower() in cmd.lower().replace("/", "\\")
        if in_st and POLICY_CMD_RE.search(cmd) and not VAULT_SAFE.match(cmd) \
                and not re.match(r"^\s*(?:&\s*)?['\"]?(?:[^\s'\"]*[\\/])?vault(?:\.cmd|\.py)?['\"]?\s+(context|projects|check|do|note|claim|release)\b", cmd, re.I):
            ask("команда затрагивает project.json или actions/")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001 — хук не должен ломать работу
        sys.exit(0)
