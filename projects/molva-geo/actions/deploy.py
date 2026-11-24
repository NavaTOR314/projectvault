"""Выкладка кода molvageo.ru: только изменения кода сайта между коммитом на проде и текущим.

Порядок: план → сверка прода (никто не правил руками) → копия заменяемых файлов на сервере →
заливка файлов из коммита → сверка md5 → сброс кэша PHP → проверка здоровья.
Запуск: `vault do deploy` (с --dry-run — только план и сверка).
"""
import os
import sys
import time

from _prod import (CODE_DIRS, REMOTE, api, base_commit, blob, deployable, git, health_report, md5, remote_md5, ssh,
                   upload)

head = os.environ["VAULT_COMMIT"]
dry = bool(os.environ.get("VAULT_DRY_RUN"))
base = base_commit()
print(f"Прод: коммит {base[:7]} → выкладываю {head[:7]}{' (проверка, без изменений)' if dry else ''}")

changes = []
for line in git("diff", "--name-status", "--no-renames", base, head).splitlines():
    st, path = line.split("\t", 1)
    changes.append((st[0], path))
dep = [(s, p) for s, p in changes if deployable(p)]
skip = [p for s, p in changes if not deployable(p)]
if skip:
    content = [p for p in skip if p.startswith("content/")]
    other = [p for p in skip if not p.startswith("content/")]
    if other:
        print("  не выкладываются (не код сайта): " + ", ".join(other[:12]) + (" …" if len(other) > 12 else ""))
    if content:
        print("  ⚠ изменены тексты content/ — они правятся через админку на проде и НЕ выкладываются: "
              + ", ".join(content) + ". Если их действительно нужно заменить — это отдельное решение с клиентом.")

upl = [p for s, p in dep if s in "AMT"]
deleted = [p for s, p in dep if s == "D"]
if not upl and not deleted:
    print(f"Нечего выкладывать: в коде сайта ({', '.join(CODE_DIRS)}) между {base[:7]} и {head[:7]} изменений нет.")
    sys.exit(0 if health_report() else 1)

print(f"План: {len(upl)} файл(ов) залить" + (f", {len(deleted)} удалено в git" if deleted else ""))
for s, p in dep:
    print(f"  {'+' if s == 'A' else '~' if s in 'MT' else '−'} {p}")

# 1. Сверка: файлы на проде должны совпадать с коммитом, который считается выложенным
rm = remote_md5([p for _, p in dep])
drift = []
for s, p in dep:
    have = rm.get(p)
    if s == "A":
        if have and have != md5(blob(head, p)):
            drift.append(f"{p} (на проде есть другой файл с этим именем)")
    elif s in "MTD":
        ok = {md5(blob(base, p))} | ({md5(blob(head, p))} if s != "D" else set())
        if have not in ok:
            drift.append(f"{p} ({'нет на проде' if not have else 'отличается от ' + base[:7]})")
if drift:
    print("✗ Прод отличается от выложенной версии — кто-то правил файлы на сервере. Выкладка остановлена:")
    for d in drift:
        print("  " + d)
    print("Сначала разберитесь, что изменено на проде (vault do prod-check), и перенесите правки в git.")
    sys.exit(4)
print("  ✓ прод совпадает с выложенной версией — чужих правок нет")

if dry:
    health_report()
    print("Проверка завершена, ничего не изменено.")
    sys.exit(0)

# 2. Копия заменяемых файлов на сервере
existing = [p for p in upl if p in rm]
if existing:
    name = f"data/backups/code-before-{head[:7]}-{time.strftime('%Y%m%d-%H%M%S')}.tgz"
    code, outp = ssh(f"cd {REMOTE} && tar czf {name} " + " ".join(existing))
    if code != 0:
        print(f"✗ не удалось сделать копию на сервере: {outp.strip()}")
        sys.exit(5)
    print(f"  ✓ копия заменяемых файлов: {REMOTE}/{name}")

# 3. Заливка: новые файлы раньше изменённых, точки входа — последними
dirs = sorted({os.path.dirname(p) for p in upl if os.path.dirname(p)})
if dirs:
    ssh(f"cd {REMOTE} && mkdir -p " + " ".join(dirs))
last = {"app/bootstrap.php", "public/index.php"}
order = [p for s, p in dep if s == "A" and p not in last] + [p for s, p in dep if s in "MT" and p not in last] + \
        [p for p in upl if p in last]
for p in order:
    upload(head, p)
    print(f"  ↑ {p}")

# 4. Сверка залитого
rm2 = remote_md5(upl)
bad = [p for p in upl if rm2.get(p) != md5(blob(head, p))]
if bad:
    print("✗ после заливки не совпали: " + ", ".join(bad) + ". Откат — из копии в data/backups на сервере.")
    sys.exit(5)
print(f"  ✓ все {len(upl)} файл(ов) на проде совпадают с {head[:7]}")

# 5. Кэш PHP и здоровье
code, body = api("opcache-reset")
print(f"  {'✓' if code == 200 else '✗'} сброс кэша PHP: {body.strip() or code}")
ok = health_report()
if deleted:
    print("⚠ удалены в git, но НЕ удалены на проде (удаляйте осознанно, вручную): " + ", ".join(deleted))
sys.exit(0 if ok else 6)
