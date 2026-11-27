"""Проверки Базы без сервера сейфа: python tests/test_station.py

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

    (PROJ / ".claude" / "rules").mkdir(parents=True)  # своё правило модуля в папке кода — должно переехать в Базу
    (PROJ / ".claude" / "rules" / "forms.md").write_text('---\npaths:\n  - "forms/**"\n  - "api/**"\n  - "x/**"\n---\n# Формы\n', "utf-8")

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
    rl = PROJ / ".claude" / "rules"
    check((ST / "projects" / "demo" / "rules" / "forms.md").is_file() and rl.resolve() == (ST / "projects" / "demo" / "rules").resolve()
          and (rl / "forms.md").is_file(), "правила модулей переехали в Базу, в папке кода — связка (Claude подхватывает их по путям)")
    code, o = vault("init", "demo")
    check("правила модулей уже в Базе" in o, "повторный vault init связку не трогает")
    ctx = vault("context", "-g", "demo")[1]
    check("- forms — Формы · пути: forms/**, api/** …+1" in ctx, "в справке правило модуля — одной строкой, пути сокращены")

    pj = ST / "projects" / "demo" / "project.json"
    p = json.loads(pj.read_text("utf-8"))
    p["checks"] = {"ok": f'"{PY}" -c "print(42)"', "bad": f'"{PY}" -c "import sys; sys.exit(1)"'}
    (ST / "projects" / "demo" / "actions" / "deploy.py").write_text(
        "import os\nprint('DEPLOYED', os.environ['VAULT_COMMIT'][:7], 'dry' if os.environ.get('VAULT_DRY_RUN') else 'real')\n")
    (ST / "projects" / "demo" / "actions" / "publish.py").write_text("print('PUBLISHED')\n")
    p["actions"] = {"deploy": {"run": "deploy.py", "requires": ["ok"], "clean": True, "description": "выкладка"},
                    "publish": {"run": "publish.py", "hours": "12:00-17:00", "days": ["mon", "tue", "wed", "thu", "fri"]}}
    pj.write_text(json.dumps(p, ensure_ascii=False), "utf-8")

    print("ядро")
    (ST / "core" / "notes").mkdir(parents=True)
    (ST / "core" / "orchestrator.md").write_text("# Роль оркестратора\n\n## Порядок\n\n1. Понять задачу.\n", "utf-8")
    (ST / "core" / "rules.md").write_text("# Общие правила Базы\n\n- по-русски\n", "utf-8")
    (ST / "core" / "journal.md").write_text("# Журнал: База\n", "utf-8")
    code, o = vault("note", "Ядро готово.\n\n**Дальше:**\n- MCP-сервер", "--by", "claude", cwd=ST)
    check(code == 0 and "MCP-сервер" in (ST / "core" / "journal.md").read_text("utf-8"), "vault note в папке Базы пишет в журнал ядра")
    (HOME / ".claude").mkdir(exist_ok=True)
    (HOME / ".claude" / "CLAUDE.md").write_text("# Моё\n\nсвоё правило\n", "utf-8")
    vault("sync", cwd=ST)
    vault("sync", cwd=ST)
    cm = (HOME / ".claude" / "CLAUDE.md").read_text("utf-8")
    check("своё правило" in cm and cm.count("Общие правила Базы") == 1, "vault sync вписывает общие правила в CLAUDE.md один раз, своё не трогает")
    mem = HOME / ".claude" / "projects" / ("".join(c if c.isalnum() else "-" for c in str(ST))) / "memory"
    check(mem.exists() and mem.resolve() == (ST / "core" / "memory").resolve(), "память Claude в папке Базы связана с core/memory")

    print("контекст")
    code, o = vault("context")
    check("Демо-сайт" in o and "vault do deploy" in o and "vault check ok" in o, "контекст проекта: карточка, действия, проверки")
    code, o = vault("context", cwd=ST)
    check("demo" in o and "оркестратор" in o.lower(), "в папке Базы — контекст оркестратора со списком проектов")
    check("### Порядок" in o and "MCP-сервер" in o, "в контексте оркестратора — роль из ядра и «Дальше» по Базе")
    check("Перегруз инструкций" not in o, "короткие инструкции — без предупреждения о перегрузе")
    (ST / "projects" / "demo" / "rules").mkdir(exist_ok=True)  # уже есть: её создал vault init
    (ST / "projects" / "demo" / "rules" / "booking.md").write_text(
        '---\ndescription: Брони — статусы и касса\npaths:\n  - "App/Booking/**"\n  - "tools/booking_test.php"\n---\n\n# Брони\n',
        "utf-8")
    (ST / "projects" / "demo" / "rules" / "pos.md").write_text("---\npaths: App/Pos/**, App/Api/Pos/**\n---\n\n# Кассы\n", "utf-8")
    code, o = vault("context")
    check("## Правила модулей" in o and "booking — Брони — статусы и касса · пути: App/Booking/**, tools/booking_test.php" in o,
          "контекст проекта: правило модуля — строкой с путями, без текста правила")
    check("pos — Кассы · пути: App/Pos/**, App/Api/Pos/**" in o, "пути через запятую и название из заголовка")
    rp = ST / "projects" / "demo" / "rules.md"
    saved = rp.read_text("utf-8")
    rp.write_text("# Правила\n" + "- правило\n" * 70, "utf-8")
    code, o = vault("context")
    check("Перегруз инструкций" in o and "71 строк при лимите 60" in o, "длинный rules.md — предупреждение о перегрузе")
    rp.write_text(saved, "utf-8")
    code, o = vault("context", cwd=TMP)
    check("не относится к Базе" in o, "чужая папка — честное сообщение")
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
    for phrase in ("покажи vault context", "контекст проекта какой?", "сделай деплой",
                   "названия лучше писать коротко, если будет написано например сброс контекста то так будет понятней"):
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

    print("API интерфейса Базы")
    api_probe = r'''
import json, sys
sys.path.insert(0, r"%s")
import station_api as A, station
class E(Exception):
    def __init__(s, code, msg): super().__init__(msg); s.code = code
def call(fn, *a):
    try: return fn(*a)
    except E as e: return {"error": e.code}
r = {}
r["read"] = A.read_file("project", "demo", "README.md", E)["text"][:8]
h0 = A.read_file("project", "demo", "notes/../README.md", E) if False else None
r["trav1"] = call(A.read_file, "project", "demo", "../demo/project.json", E)
r["trav2"] = call(A.read_file, "project", "demo", "C:/Windows/win.ini", E)
r["binary"] = call(A.read_file, "project", "demo", "x.exe", E)
cur = A.read_file("project", "demo", "rules.md", E)
r["save"] = A.save_file("project", "demo", "rules.md", cur["text"] + "\n- новое правило\n", cur["hash"], E)["ok"]
r["conflict"] = call(A.save_file, "project", "demo", "rules.md", "x", cur["hash"], E)
r["badjson"] = call(A.save_file, "project", "demo", "project.json", "{не json", A.read_file("project", "demo", "project.json", E)["hash"], E)
pj = A.read_file("project", "demo", "project.json", E)
r["wrongid"] = call(A.save_file, "project", "demo", "project.json", '{"id": "other"}', pj["hash"], E)
r["newnote"] = A.save_file("project", "demo", "notes/idea.md", "# Идея\n", None, E)["ok"]
r["dupnote"] = call(A.save_file, "project", "demo", "notes/idea.md", "# x\n", None, E)
r["delrules"] = call(A.delete_file, "project", "demo", "rules.md", E)
r["delnote"] = A.delete_file("project", "demo", "notes/idea.md", E)["ok"]
r["doc"] = call(A.read_file, "core", "", "vault.py", E)
r["core_read"] = A.read_file("core", "", "core/orchestrator.md", E)["text"][:6]
r["core_note"] = A.save_file("core", "", "core/notes/idea.md", "# Идея\n", None, E)["ok"]
r["core_delnote"] = A.delete_file("core", "", "core/notes/idea.md", E)["ok"]
r["core_delrules"] = call(A.delete_file, "core", "", "core/rules.md", E)
cr = A.read_file("core", "", "core/rules.md", E)
A.save_file("core", "", "core/rules.md", cr["text"] + "- новое общее правило\n", cr["hash"], E)
import pathlib
r["rules_synced"] = "новое общее правило" in (pathlib.Path.home() / ".claude" / "CLAUDE.md").read_text("utf-8")
A.handle("/api/station/journal/add", {"id": "core", "text": "запись из интерфейса"}, E, {})
cd = A.core_detail()
r["core_journal"] = cd["journal"][0]["text"] == "запись из интерфейса" and cd["next"] == ["MCP-сервер"]
r["core_files"] = sorted(x["path"] for x in cd["files"])
r["core_search"] = sorted(set(x["scope"] for x in A.search("Понять задачу")))
r["skill"] = A.new_item("skill", "client-report", "Отчёт клиенту", E)["path"]
r["skill_read"] = "client-report" in A.read_file("skill", "client-report", "SKILL.md", E)["text"]
r["agent"] = A.new_item("agent", "reviewer", "Проверяет изменения", E)["path"]
p = station.load_project("demo")
station.note_add(p, "Сделали форму.\n\n**Дальше:**\n- ускорить письмо\n- бэкап базы", "claude")
r["next"] = station.next_items(p)
r["search"] = len(A.search("ускорить письмо"))
ov = A.overview({})
r["ov"] = [x["id"] for x in ov["projects"]]
d = A.project_detail("demo", {}, E)
r["gates"] = sorted(d["gates"])
H = lambda path, body: call(A.handle, "/api/station/" + path, body, E, {})
r["rename"] = H("project/rename", {"id": "demo", "title": "  Демо   сайт 2 "})
r["rename_card"] = [station.load_project("demo")[k] for k in ("id", "title", "folder")]
r["rename_empty"] = H("project/rename", {"id": "demo", "title": "   "})
r["rename_trav"] = H("project/rename", {"id": "../projects/demo", "title": "x"})
g = lambda **b: H("groups", b)
r["g_create"] = g(op="create", name="Подработки")
r["g_dup"] = g(op="create", name=" подработки ")
r["g_move"] = g(op="move", id="demo", name="Подработки")
r["g_move_new"] = g(op="move", id="demo", name="Клиенты")
r["g_rename"] = g(op="rename", name="клиенты", new="Свои")
r["g_rename_dup"] = g(op="rename", name="Свои", new="Подработки")
r["g_ov"] = A.overview({})["project_groups"]
r["g_unknown"] = g(op="move", id="nope", name="Свои")
r["g_out"] = g(op="move", id="demo", name="")
r["g_delete"] = g(op="delete", name="Подработки")
r["g_delete_missing"] = g(op="delete", name="Подработки")
r["g_badop"] = g(op="drop")
r["g_projects"] = [x["id"] for x in station.all_projects()]
# «Сейчас», короткий журнал в справке, скилы только для не-Claude
pd = station.project_dir("demo"); p = station.load_project("demo")
r["st_tpl"] = (pd / "status.md").is_file() and "Не заполнено" in station.project_context(p, skills=False)
(pd / "status.md").write_text("# Сейчас\n\n**Где остановились:** форма готова\n", "utf-8")
c1, _ = station.context_for(p["folder"], skills=False)
r["st_in_ctx"] = "форма готова" in c1 and "Не заполнено" not in c1
r["skills_split"] = ["Скилы Базы" in c1, "Скилы Базы" in station.project_context(p)]
for i in range(5):
    station.note_add(p, f"**Запись {i}**\n\nвторая строка {i}", "claude")
tail = station.project_context(p, skills=False).split("## Последние записи журнала")[1].split("## Как работать")[0]
r["journal_lines"] = [l.split(": ", 1)[1] for l in tail.splitlines() if l.startswith("- ")]
(pd / "status.md").write_text("x" * 3100, "utf-8")
r["st_over"] = any("status.md" in x for x in station.overload(p))
# Stop-хук: просьба записать сводку после 5 сообщений пользователя без `vault note`
tr = station.root().parent / "tr.jsonl"
U = lambda t: json.dumps({"type": "user", "message": {"role": "user", "content": t}}, ensure_ascii=False)
T = lambda name, inp: json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]}}, ensure_ascii=False)
res_ = json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}})
rows = [U("привет"), T("PowerShell", {"command": '.\\bin\\vault.cmd note "итог" --by claude'}), U("<system-reminder>x</system-reminder>"),
        res_, T("Edit", {"new_string": "vault note -g x"}), T("Bash", {"command": "python - <<EOF\nx = '`vault note \"y\"'\nEOF"})]
rows += [U(f"вопрос {i}") for i in range(4)]
tr.write_text("\n".join(rows) + "\n", "utf-8")
hk = {"cwd": p["folder"], "transcript_path": str(tr), "session_id": "s1"}
r["nudge_4"] = station.summary_nudge(hk)
tr.write_text("\n".join(rows + [U("вопрос 5")]) + "\n", "utf-8")
r["turns"] = list(station.turns_since_summary(tr))
r["nudge_5"] = "vault note -g demo" in station.summary_nudge(hk)
r["nudge_again"] = station.summary_nudge(hk)
r["nudge_active"] = station.summary_nudge({**hk, "session_id": "s2", "stop_hook_active": True})
r["nudge_outside"] = station.summary_nudge({**hk, "session_id": "s3", "cwd": str(station.root().parent)})
import subprocess
cp = subprocess.run([sys.executable, r"%s\vault.py", "context", "--stop-hook"], input=json.dumps({**hk, "session_id": "s4"}),
                    capture_output=True, text=True, encoding="utf-8")
r["nudge_cli"] = json.loads(cp.stdout or "{}").get("decision")
print(json.dumps(r, ensure_ascii=False))
''' % (str(APP), str(APP))
    r = subprocess.run([PY, "-c", api_probe], env=ENV, capture_output=True, text=True, encoding="utf-8")
    try:
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        res = {}
        print(r.stdout, r.stderr)
    check(res.get("read", "").startswith("#"), "чтение описания проекта")
    check(res.get("trav1") == {"error": 400} and res.get("trav2", {}).get("error") in (400, 403), "выйти за папку проекта нельзя")
    check(res.get("binary", {}).get("error") == 400, "двоичные файлы не открываются")
    check(res.get("save") is True, "правка правил сохраняется")
    check(res.get("conflict") == {"error": 409}, "если файл изменился после открытия — конфликт, а не перезапись")
    check(res.get("badjson") == {"error": 400} and res.get("wrongid") == {"error": 400}, "карточка проекта проверяется перед сохранением")
    check(res.get("newnote") is True and res.get("dupnote") == {"error": 409}, "новая заметка создаётся, повторная — не затирает")
    check(res.get("delrules") == {"error": 403} and res.get("delnote") is True, "удалять можно только заметки и память")
    check(res.get("doc") == {"error": 403}, "в ядре доступны только core/, docs/*.md, AGENTS.md, README.md")
    check(res.get("core_read") == "# Роль" and res.get("core_note") is True and res.get("core_delnote") is True
          and res.get("core_delrules") == {"error": 403}, "ядро: чтение, заметки создаются и удаляются, правила не удаляются")
    check(res.get("rules_synced") is True, "сохранение общих правил сразу обновляет глобальные инструкции")
    check(res.get("core_journal") is True, "журнал ядра: запись из интерфейса и «Дальше»")
    check(res.get("core_files") == ["core/journal.md", "core/orchestrator.md", "core/rules.md"], "файлы ядра — без лишнего")
    check(res.get("core_search") == ["core"], "поиск находит текст в ядре")
    check(res.get("skill") == "SKILL.md" and res.get("skill_read") and res.get("agent") == "reviewer.md", "скил и агент создаются из шаблона")
    check(res.get("next") == ["ускорить письмо", "бэкап базы"], "«Дальше» берётся из последней записи журнала")
    check(res.get("search", 0) >= 1, "поиск по Базе находит запись журнала")
    check(res.get("ov") == ["demo"] and res.get("gates") == ["deploy", "publish"], "сводка и карточка проекта собираются")
    check(res.get("rename") == {"ok": True, "title": "Демо сайт 2"} and res.get("rename_card") == ["demo", "Демо сайт 2", str(PROJ)],
          "переименование меняет только название проекта (код и папка прежние)")
    check(res.get("rename_empty") == {"error": 400} and res.get("rename_trav") == {"error": 400},
          "пустое название и чужой путь вместо кода проекта — отказ")
    check(res.get("g_create") == {"groups": [{"name": "Подработки", "projects": []}]} and res.get("g_dup") == {"error": 400},
          "группа создаётся, вторая с тем же названием (без учёта регистра) — нет")
    check(res.get("g_move") == {"groups": [{"name": "Подработки", "projects": ["demo"]}]}, "проект переносится в группу")
    check(res.get("g_move_new") == {"groups": [{"name": "Подработки", "projects": []}, {"name": "Клиенты", "projects": ["demo"]}]},
          "перенос в новую группу создаёт её, проект — только в одной группе")
    check(res.get("g_rename", {}).get("groups", [{}])[-1] == {"name": "Свои", "projects": ["demo"]}
          and res.get("g_rename_dup") == {"error": 400}, "группа переименовывается, занятое название — отказ")
    check(res.get("g_ov") == [{"name": "Подработки", "projects": []}, {"name": "Свои", "projects": ["demo"]}], "сводка отдаёт группы")
    check(res.get("g_unknown") == {"error": 400} and res.get("g_badop") == {"error": 400}, "чужой проект и неизвестная операция — отказ")
    check(res.get("g_out") == {"groups": [{"name": "Подработки", "projects": []}, {"name": "Свои", "projects": []}]},
          "проект убирается из групп")
    check(res.get("g_delete") == {"groups": [{"name": "Свои", "projects": []}]} and res.get("g_delete_missing") == {"error": 400},
          "группа удаляется")
    check(res.get("g_projects") == ["demo"], "файл групп не считается проектом")
    check(res.get("st_tpl") is True and res.get("st_in_ctx") is True, "«Сейчас»: новый проект с пустым шаблоном, заполненное — в справке")
    check(res.get("skills_split") == [False, True], "скилы — в справке для Codex и Gemini, не в хуке Claude (он видит их сам)")
    check(res.get("journal_lines") == ["Запись 4", "Запись 3", "Запись 2"], "в справке — 3 последние записи журнала по строке")
    check(res.get("st_over") is True, "«Сейчас» длиннее 3000 знаков — предупреждение о перегрузе")
    check(res.get("nudge_4") == "" and res.get("turns") == [6, 5] and res.get("nudge_5") is True,
          "сводка: просьба только после 5 сообщений пользователя без vault note (служебные и правки файлов не в счёт)")
    check(res.get("nudge_again") == "" and res.get("nudge_active") == "" and res.get("nudge_outside") == "",
          "сводка: не просит повторно подряд, по ходу своей просьбы и вне папок Базы")
    check(res.get("nudge_cli") == "block", "Stop-хук отдаёт решение block с просьбой")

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

    print("закрытая папка целиком")
    sec = PROJ / "secrets"
    sec.mkdir()
    (sec / "old.txt").write_text("x", "utf-8")
    code, o = vault("protect", str(sec))
    check(code == 0 and "Защищена папка" in o, "vault protect принимает папку")
    check("/secrets/" in (PROJ / ".git" / "info" / "exclude").read_text("utf-8"), "папка — в личных исключениях git")
    (sec / "new.txt").write_text("x", "utf-8")  # появился после закрытия

    def hook_env(payload):
        r = subprocess.run([PY, str(hook)], input=json.dumps(payload), env=ENV, capture_output=True, text=True, encoding="utf-8")
        return r.returncode

    check(hook_env({"tool_name": "Read", "tool_input": {"file_path": str(sec / "new.txt")}, "cwd": str(PROJ)}) == 2,
          "файл, появившийся в закрытой папке позже, тоже не читается")
    check(hook_env({"tool_name": "Read", "tool_input": {"file_path": str(PROJ / "index.php")}, "cwd": str(PROJ)}) == 0,
          "файлы рядом с закрытой папкой читаются")
    check(hook_env({"tool_name": "Bash", "tool_input": {"command": "cat secrets/new.txt"}, "cwd": str(PROJ)}) == 2,
          "команда с путём внутрь закрытой папки — отказ")
    check(hook_env({"tool_name": "Bash", "tool_input": {"command": "git grep -n secretsauce"}, "cwd": str(PROJ)}) == 0,
          "похожее слово в команде — не отказ")
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("\nВСЁ ПРОШЛО" if not fails else f"\nПРОВАЛОВ: {fails}")
sys.exit(1 if fails else 0)
