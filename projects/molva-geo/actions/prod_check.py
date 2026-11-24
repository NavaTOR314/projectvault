"""Сверка прода molvageo.ru с последним выложенным коммитом + здоровье сайта. Ничего не меняет.

Запуск: `vault do prod-check`.
"""
import sys

from _prod import base_commit, blob, deployable, git, health_report, md5, remote_md5

base = base_commit()
files = [p for p in git("ls-tree", "-r", "--name-only", base).splitlines() if deployable(p)]
print(f"Сверяю код на проде с коммитом {base[:7]}: {len(files)} файл(ов)")
rm = remote_md5(files)
missing = [p for p in files if p not in rm]
changed = [p for p in files if p in rm and rm[p] != md5(blob(base, p))]
if not missing and not changed:
    print(f"  ✓ все {len(files)} файл(ов) совпадают — на проде ровно выложенная версия")
for p in changed:
    print(f"  ✗ отличается на проде: {p}")
for p in missing:
    print(f"  ✗ нет на проде: {p}")
ok = health_report()
sys.exit(0 if ok and not missing and not changed else 1)
