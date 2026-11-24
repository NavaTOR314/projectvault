"""Проверки станции без сервера сейфа: python tests/test_station.py

Временная станция (VAULT_STATION), временные данные (VAULT_HOME), временный «домашний» каталог
(USERPROFILE — чтобы не трогать настоящий ~/.claude) и временный git-проект.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
PY = sys.executable
TMP = Path(tempfile.mkdtemp(prefix="pv-station-"))
ST, DATA, HOME, PROJ = TMP / "station", TMP / "data", TMP / "home", TMP / "client_site"
for d in (ST, DATA, HOME, PROJ):
    d.mkdir()
ENV = dict(os.environ, VAULT_STATION=str(ST), VAULT_HOME=str(DATA), VAULT_PORT="47897", USERPROFILE=str(HOME),
           HOME=str(HOME), PYTHONIOENCODING="utf-8", VAULT_AGENT="")
fails = 0


def check(cond, msg):
    global fails
    print(("  ok   " if cond else "  FAIL ") + msg, flush=True)
    fails += 0 if cond else 1


def vault(*args, cwd=PROJ, env=None):
    r = subprocess.run([PY, str(APP / "vault.py"), *args], cwd=str(cwd), env=env or ENV, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout + r.stderr


def git(*args):
    return subprocess.run(["git", *args], cwd=str(PROJ), capture_output=True, text=True).stdout.strip()


try:
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t"); git("config", "user.name", "t")
    (PROJ / "index.php").write_text("<?php echo 1;\n")
    git("add", "-A"); git("commit", "-q", "-m", "init")

    print("init")
    code, o = vault("init", "demo", "--title", "Демо-сайт", "--client", "Клиент")
    check(code == 0, "vault init без сервера сейфа работает")
    check(git("status", "--porcelain") == "", "в папке проекта не появилось ни одного файла")
    check((ST / "projects" / "demo" / "project.json").is_file(), "карточка проекта создана в станции")
    ex = (PROJ / ".git" / "info" / "exclude").read_text("utf-8")
    check(".claude/" in ex and "*.pem" in ex, "личные исключения — в .git/info/exclude")
    check((PROJ / ".git" / "hooks" / "pre-commit").is_file(), "проверка коммитов — в .git/hooks")
    mem = HOME / ".claude" / "projects" / ("".join(c if c.isalnum() else "-" for c in str(PROJ))) / "memory"
    check(mem.exists() and mem.resolve() == (ST / "projects" / "demo" / "memory").resolve(),
          "память Claude по проекту связана с библиотекой станции")

    pj = ST / "projects" / "demo" / "project.json"
    p = json.loads(pj.read_text("utf-8"))
    p["checks"] = {"ok": f'"{PY}" -c "print(42)"', "bad": f'"{PY}" -c "import sys; sys.exit(1)"'}
    (ST / "projects" / "demo" / "actions" / "deploy.py").write_text(
        "import os\nprint('DEPLOYED', os.environ['VAULT_COMMIT'][:7], 'dry' if os.environ.get('VAULT_DRY_RUN') else 'real')\n")
    (ST / "projects" / "demo" / "actions" / "publish.py").write_text("print('PUBLISHED')\n")
    p["actions"] = {"deploy": {"run": "deploy.py", "requires": ["ok"], "clean": True, "description": "выкладка"},
                    "publish": {"run": "publish.py", "hours": "12:00-17:00", "days": ["mon", "tue", "wed", "thu", "fri"]}}
    pj.write_text(json.dumps(p, ensure_ascii=False), "utf-8")

    print("контекст")
    code, o = vault("context")
    check("Демо-сайт" in o and "vault do deploy" in o and "vault check ok" in o, "контекст проекта: карточка, действия, проверки")
    code, o = vault("context", cwd=ST)
    check("demo" in o and "оркестратор" in o.lower(), "в папке станции — контекст оркестратора со списком проектов")
    code, o = vault("context", cwd=TMP)
    check("не относится к станции" in o, "чужая папка — честное сообщение")
    r = subprocess.run([PY, str(APP / "vault.py"), "context", "--hook"], input=json.dumps({"cwd": str(PROJ)}),
                       env=ENV, capture_output=True, text=True, encoding="utf-8")
    hj = json.loads(r.stdout)
    check(hj["hookSpecificOutput"]["hookEventName"] == "SessionStart" and "Демо-сайт" in hj["hookSpecificOutput"]["additionalContext"],
          "хук SessionStart отдаёт контекст проекта в JSON")
    r = subprocess.run([PY, str(APP / "vault.py"), "context", "--hook"], input=json.dumps({"cwd": str(TMP)}),
                       env=ENV, capture_output=True, text=True)
    check(r.returncode == 0 and r.stdout.strip() == "", "вне проектов хук молчит и не ломает запуск")
    r = subprocess.run([PY, str(APP / "vault.py"), "context", "--hook"], input="не json", env=ENV, capture_output=True, text=True)
    check(r.returncode == 0, "испорченный ввод не ломает хук")

    print("ретроспектива по слову «контекст»")
    raw_env = {k: v for k, v in ENV.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}  # как запускает Claude

    def prompt_hook(text):
        r = subprocess.run([PY, str(APP / "vault.py"), "context", "--prompt-hook"],
                           input=json.dumps({"prompt": text, "transcript_path": "C:/t.jsonl"}, ensure_ascii=False).encode("utf-8"),
                           env=raw_env, capture_output=True)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    for phrase in ("контекст", "Контекст!", "давай сбросим контекст", "очистим сессию", "ретро"):
        code, o = prompt_hook(phrase)
        check(code == 0 and "session-retro" in json.loads(o)["hookSpecificOutput"]["additionalContext"],
              f"«{phrase}» запускает ретроспективу")
    for phrase in ("покажи vault context", "контекст проекта какой?", "сделай деплой"):
        code, o = prompt_hook(phrase)
        check(code == 0 and o.strip() == "", f"«{phrase}» — не триггер")
    r = subprocess.run([PY, str(APP / "claude_hook.py")], env=raw_env, capture_output=True,
                       input=json.dumps({"tool_name": "Read", "tool_input": {"file_path": "C:/Проекты/сайт/.env"},
                                         "cwd": "C:/Проекты"}, ensure_ascii=False).encode("utf-8"))
    check(r.returncode == 2, "хук защиты понимает кириллические пути (UTF-8 от Claude)")

    print("проверки и действия")
    code, o = vault("do", "deploy")
    check(code == 3 and "vault check ok" in o, "без проверки действие остановлено, маршрут указан")
    code, o = vault("check", "ok")
    check(code == 0 and "✓ ok" in o, "проверка прошла и поставила отметку")
    code, o = vault("check", "bad")
    check(code == 1 and "✗ bad" in o, "проваленная проверка — код 1")
    code, o = vault("do", "deploy", "--by", "tester")
    check(code == 0 and "DEPLOYED" in o and "real" in o, "после проверки действие выполняется")
    check("vault do deploy" in (ST / "projects" / "demo" / "journal.md").read_text("utf-8"), "действие записано в журнал")
    (PROJ / "index.php").write_text("<?php echo 2;\n")
    code, o = vault("do", "deploy")
    check(code == 3 and "незакоммиченные" in o, "незакоммиченные изменения останавливают выкладку")
    code, o = vault("check", "ok")
    check("отметка не ставится" in o, "проверка на грязном дереве не ставит отметку")
    git("commit", "-qam", "change")
    code, o = vault("do", "deploy")
    check(code == 3 and "для коммита" in o, "новый коммит требует новой проверки")
    vault("check", "ok")
    p["checks"]["ok"] = f'"{PY}" -c "print(43)"'
    pj.write_text(json.dumps(p, ensure_ascii=False), "utf-8")
    code, o = vault("do", "deploy")
    check(code == 3, "изменили саму проверку — старая отметка недействительна")
    vault("check", "ok")
    code, o = vault("do", "deploy", "--dry-run")
    check(code == 0 and "dry" in o, "--dry-run передаётся сценарию")

    print("время и дни")
    e = dict(ENV, VAULT_NOW="2026-11-25T19:40")  # среда
    code, o = vault("do", "publish", env=e)
    check(code == 3 and "19:40" in o and "позже" in o, "вне окна 12:00-17:00 — «вернитесь позже»")
    code, o = vault("do", "publish", env=dict(ENV, VAULT_NOW="2026-11-25T13:00"))
    check(code == 0 and "PUBLISHED" in o, "в окне — выполняется")
    code, o = vault("do", "publish", env=dict(ENV, VAULT_NOW="2026-11-28T13:00"))  # суббота
    check(code == 3 and "сегодня сб" in o, "в выходной — отказ с днём недели")

    print("блокировки и журнал")
    code, o = vault("claim", "--by", "agent-A", "--task", "форма")
    check(code == 0, "проект занят агентом A")
    code, o = vault("claim", "--by", "agent-B")
    check(code != 0 and "занят" in o, "второй исполнитель не может занять")
    code, o = vault("do", "deploy", "--by", "agent-B")
    check(code == 3 and "занят" in o, "чужое действие при занятом проекте остановлено")
    code, o = vault("context")
    check("agent-A" in o, "контекст показывает, кто занял")
    code, o = vault("release", "--by", "agent-A")
    check(code == 0, "освобождение")
    code, o = vault("note", "починил форму", "--by", "agent-A")
    check(code == 0 and "починил форму" in (ST / "projects" / "demo" / "journal.md").read_text("utf-8"), "запись в журнал")
    code, o = vault("projects", cwd=TMP)
    check("demo" in o, "реестр проектов")

    print("охрана доступов")
    p["guard"] = {"secrets": ["SFTP"], "allow": ["do", "ssh"]}
    pj.write_text(json.dumps(p, ensure_ascii=False), "utf-8")
    probe = (
        "import sys, os; sys.path.insert(0, r'%s'); import vault\n"
        "vault.call = lambda path, body=None: {'secrets': [{'name': 'SFTP', 'type': 'token', 'values': {'value': 'x'*20}},"
        " {'name': 'API', 'type': 'token', 'values': {'value': 'y'*20}}]}\n"
        "print('RUN', [s['name'] for s in vault.fetch(['demo'], 'run', '')])\n"
        "print('DO', [s['name'] for s in vault.fetch(['demo'], 'do', '', ['SFTP'])])\n"
        "vault.fetch(['demo'], 'run', '', ['SFTP'])\nprint('NOT-STOPPED')\n" % str(APP))
    r = subprocess.run([PY, "-c", probe], env=ENV, capture_output=True, text=True, encoding="utf-8", cwd=str(PROJ))
    o = r.stdout + r.stderr
    check("RUN ['API']" in o, "vault run не получает охраняемый доступ")
    check("DO ['SFTP'" in o, "vault do получает охраняемый доступ")
    check("NOT-STOPPED" not in o and "охраняется" in o, "прямой запрос охраняемого доступа остановлен с маршрутом")

    print("хук: правила проекта — только с подтверждением")
    hook = APP / "claude_hook.py"

    def run_hook(payload):
        r = subprocess.run([PY, str(hook)], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8")
        return r.returncode, r.stdout

    real_pj = str(APP / "projects" / "x" / "project.json")
    code, o = run_hook({"tool_name": "Edit", "tool_input": {"file_path": real_pj}, "cwd": str(APP)})
    check(code == 0 and '"ask"' in o, "правка project.json — спросить человека")
    code, o = run_hook({"tool_name": "Write", "tool_input": {"file_path": str(APP / "projects" / "x" / "actions" / "deploy.py")}, "cwd": str(APP)})
    check('"ask"' in o, "правка сценария действия — спросить человека")
    code, o = run_hook({"tool_name": "Read", "tool_input": {"file_path": real_pj}, "cwd": str(APP)})
    check(code == 0 and o.strip() == "", "чтение карточки — без вопросов")
    code, o = run_hook({"tool_name": "Write", "tool_input": {"file_path": str(APP / "projects" / "x" / "notes" / "a.md")}, "cwd": str(APP)})
    check(o.strip() == "", "заметки пишутся свободно")
    code, o = run_hook({"tool_name": "PowerShell", "tool_input": {"command": "Set-Content projects\\x\\project.json '{}'"}, "cwd": str(APP)})
    check('"ask"' in o, "команда, меняющая project.json, — спросить человека")
    code, o = run_hook({"tool_name": "PowerShell", "tool_input": {"command": "vault do deploy"}, "cwd": str(APP)})
    check(o.strip() == "", "команды станции — без вопросов")
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\nВСЁ ПРОШЛО" if not fails else f"\nПРОВАЛОВ: {fails}")
sys.exit(1 if fails else 0)
