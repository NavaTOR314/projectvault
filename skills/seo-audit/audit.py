"""SEO-аудит сайта: карта сайта → каждая страница → отчёт в Markdown.

Только стандартная библиотека Python. Ходит только GET-запросами, по редиректам не идёт (3xx — это и есть ответ),
между запросами пауза. Пример:

    python audit.py https://example.ru --out report.md
    python audit.py https://example.ru --counter 12345678 --capture "id=\"leadForm\",action=\"/api/lead" --limit 100
"""
from __future__ import annotations

import argparse
import gzip
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from html.parser import HTMLParser

UA = "BazaSeoAudit/1.0 (+site audit)"
MAX_BYTES = 2_000_000
SKIP_TEXT = {"script", "style", "noscript", "svg", "nav", "header", "footer", "form", "template"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):  # 3xx не догоняем — это и есть ответ страницы
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def fetch(url: str, timeout: float = 10.0) -> dict:
    """{status, headers, body, ms, error}. Сеть упала — status None и текст ошибки."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    t0 = time.monotonic()
    try:
        with OPENER.open(req, timeout=timeout) as r:
            status, headers, raw = r.status, dict(r.headers), r.read(MAX_BYTES)
    except urllib.error.HTTPError as e:
        status, headers = e.code, dict(e.headers or {})
        try:
            raw = e.read(MAX_BYTES)
        except Exception:  # noqa: BLE001
            raw = b""
    except Exception as e:  # noqa: BLE001 — сеть, DNS, таймаут, пустой ответ
        return {"status": None, "headers": {}, "body": "", "ms": int((time.monotonic() - t0) * 1000), "error": str(e)[:200]}
    if headers.get("Content-Encoding", "").lower() == "gzip":
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    m = re.search(r"charset=([\w-]+)", headers.get("Content-Type", ""), re.I)
    body = raw.decode(m.group(1) if m else "utf-8", "replace")
    return {"status": status, "headers": {k.lower(): v for k, v in headers.items()}, "body": body,
            "ms": int((time.monotonic() - t0) * 1000), "error": None}


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.in_title = None, False
        self.meta: dict[str, str] = {}
        self.canonical = None
        self.h1: list[str] = []
        self._h1 = None
        self.forms = 0
        self.jsonld: list[str] = []
        self._script_ld = False
        self._buf: list[str] = []
        self.skip = 0
        self.zones = {"main": [], "article": [], "body": []}
        self._zone_depth = {"main": 0, "article": 0, "body": 0}
        self.lang = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang")
        if tag == "title" and self.title is None:
            self.in_title, self._buf = True, []
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key:
                self.meta[key] = a.get("content", "")
        elif tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical = a.get("href", "")
        elif tag == "h1":
            self._h1 = []
        elif tag == "form":
            self.forms += 1
        elif tag == "script" and "ld+json" in a.get("type", "").lower():
            self._script_ld, self._buf = True, []
        if tag in self._zone_depth:
            self._zone_depth[tag] += 1
        if tag in SKIP_TEXT:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag == "title" and self.in_title:
            self.title, self.in_title = " ".join("".join(self._buf).split()), False
        elif tag == "h1" and self._h1 is not None:
            self.h1.append(" ".join("".join(self._h1).split()))
            self._h1 = None
        elif tag == "script" and self._script_ld:
            self.jsonld.append("".join(self._buf))
            self._script_ld = False
        if tag in self._zone_depth and self._zone_depth[tag] > 0:
            self._zone_depth[tag] -= 1
        if tag in SKIP_TEXT and self.skip > 0:
            self.skip -= 1

    def handle_data(self, data):
        if self.in_title or self._script_ld:
            self._buf.append(data)
        if self._h1 is not None:
            self._h1.append(data)
        if self.skip == 0:
            for z, d in self._zone_depth.items():
                if d > 0:
                    self.zones[z].append(data)

    def text(self) -> str:
        for z in ("main", "article", "body"):
            t = " ".join(" ".join(self.zones[z]).split())
            if t:
                return t
        return ""


def ld_types(blocks: list[str]) -> list[str]:
    out = []

    def walk(x):
        if isinstance(x, dict):
            t = x.get("@type")
            if isinstance(t, str):
                out.append(t)
            elif isinstance(t, list):
                out.extend(str(i) for i in t)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    for b in blocks:
        try:
            walk(json.loads(b))
        except ValueError:
            out.append("ошибка JSON-LD")
    return sorted(set(out))


def sitemap_urls(base: str, robots_body: str) -> tuple[list[str], list[str]]:
    """Адреса из карт сайта (индекс карт — на уровень вглубь). Вернёт (адреса, заметки)."""
    maps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots_body or "") or [urllib.parse.urljoin(base, "/sitemap.xml")]
    urls, notes, seen = [], [], set()
    queue = list(maps)
    depth = {m: 0 for m in maps}
    while queue:
        m = queue.pop(0)
        if m in seen:
            continue
        seen.add(m)
        r = fetch(m)
        if r["status"] != 200:
            notes.append(f"карта `{m}` отвечает {r['status'] or r['error']}")
            continue
        locs = [html.unescape(x.strip()) for x in re.findall(r"<loc>\s*(.*?)\s*</loc>", r["body"], re.S)]
        if "<sitemapindex" in r["body"]:
            for x in locs:
                if depth[m] < 1:
                    depth[x] = depth[m] + 1
                    queue.append(x)
        else:
            notes.append(f"карта `{m}`: {len(locs)} адресов")
            urls += locs
    uniq = list(dict.fromkeys(urls))
    if len(uniq) < len(urls):
        notes.append(f"в картах повторы: {len(urls) - len(uniq)}")
    return uniq, notes


def same_host(u: str, host: str) -> bool:
    h = urllib.parse.urlsplit(u).hostname or ""
    return h.lower().removeprefix("www.") == host.lower().removeprefix("www.")


def audit_page(url: str, host: str, counter: str | None, capture: list[str]) -> dict:
    r = fetch(url)
    if r["status"] == 200 and r["error"] is None:
        pass
    elif r["status"] is None or r["status"] >= 500:
        time.sleep(2)  # один повтор при сбое сети и 5xx
        r = fetch(url)
    row = {"url": url, "path": urllib.parse.urlsplit(url).path or "/", "status": r["status"], "ms": r["ms"],
           "error": r["error"], "location": r["headers"].get("location")}
    if r["status"] != 200:
        return row
    p = PageParser()
    try:
        p.feed(r["body"])
    except Exception:  # noqa: BLE001 — кривая разметка не роняет аудит
        pass
    robots_meta = (p.meta.get("robots", "") + " " + r["headers"].get("x-robots-tag", "")).lower()
    canon = p.canonical
    if canon:
        cu = urllib.parse.urljoin(url, canon)
        canon_self = cu.rstrip("/") == url.rstrip("/")
    else:
        cu, canon_self = None, None
    body = r["body"]
    # счётчик бывает встроен (mc.yandex.ru, ym(...)) или подгружается скриптом по номеру (data-metrika="…")
    has_metrika = (counter in body) if counter else bool(re.search(r"mc\.yandex\.ru/(metrika|watch)|ym\(\s*\d+|metrika", body, re.I))
    row.update({
        "title": p.title, "description": p.meta.get("description"), "h1": p.h1, "canonical": cu,
        "canonical_self": canon_self, "noindex": "noindex" in robots_meta, "metrika": has_metrika,
        "capture": (any(m in body for m in capture) if capture else p.forms > 0),
        "words": len([w for w in re.findall(r"\w+", p.text().lower()) if len(w) >= 2]),
        "schema": ld_types(p.jsonld), "og": "og:title" in p.meta, "lang": p.lang,
    })
    return row


def site_checks(base: str, host: str) -> tuple[list[str], str]:
    out = []
    bare = host.removeprefix("www.")
    robots = fetch(urllib.parse.urljoin(base, "/robots.txt"))
    if robots["status"] != 200:
        out.append(f"✗ robots.txt отвечает {robots['status'] or robots['error']}")
    else:
        rb = robots["body"]
        out.append("✓ robots.txt есть" + ("" if re.search(r"(?im)^\s*sitemap:", rb) else " — ✗ без строки Sitemap:"))
        blocks = re.split(r"(?im)^\s*user-agent:", rb)
        for blk in blocks[1:]:
            agent = blk.splitlines()[0].strip()
            if agent in ("*", "Yandex", "Googlebot") and re.search(r"(?im)^\s*disallow:\s*/\s*$", blk):
                out.append(f"✗ robots.txt закрывает весь сайт для `{agent}` (Disallow: /)")
    for scheme, h in (("http", bare), ("http", "www." + bare), ("https", "www." + bare if not host.startswith("www.") else bare)):
        u = f"{scheme}://{h}/"
        if u.rstrip("/") == base.rstrip("/"):
            continue
        r = fetch(u)
        if r["status"] in (301, 308):
            out.append(f"✓ {u} → {r['headers'].get('location')} ({r['status']})")
        elif r["status"] in (302, 307):
            out.append(f"⚠ {u} → {r['headers'].get('location')} — временный редирект ({r['status']}), нужен 301")
        else:
            out.append(f"✗ {u} — {r['status'] or 'нет ответа: ' + str(r['error'])} (ожидался 301 на основной адрес)")
    r = fetch(urllib.parse.urljoin(base, "/proverka-404-baza-audit/"))
    out.append("✓ несуществующая страница отвечает 404" if r["status"] in (404, 410)
               else f"✗ несуществующая страница отвечает {r['status']} (нужен 404 — иначе мусор попадёт в индекс)")
    return out, robots.get("body", "")


def report(base: str, rows: list[dict], site: list[str], notes: list[str], counter: str | None, capture: list[str]) -> str:
    issues: dict[str, list[str]] = defaultdict(list)
    ok = [r for r in rows if r["status"] == 200]
    for r in rows:
        if r["status"] != 200:
            why = f"{r['status']}" + (f" → {r['location']}" if r.get("location") else "") if r["status"] else f"нет ответа ({r['error']})"
            issues["broken — в карте, но не 200"].append(f"`{r['path']}` — {why}")
    for r in ok:
        if r["noindex"]:
            issues["closed_in_map — в карте, но закрыта noindex"].append(f"`{r['path']}`")
        if r["canonical"] and not r["canonical_self"]:
            issues["closed_in_map — canonical на другую страницу"].append(f"`{r['path']}` → {r['canonical']}")
        if not r["title"]:
            issues["meta — нет title"].append(f"`{r['path']}`")
        elif len(r["title"]) > 70:
            issues["meta — title длиннее 70 знаков (обрежется)"].append(f"`{r['path']}` — {len(r['title'])}")
        if not r["description"]:
            issues["meta — нет description"].append(f"`{r['path']}`")
        elif not 70 <= len(r["description"]) <= 170:
            issues["meta — description короче 70 или длиннее 170 знаков"].append(f"`{r['path']}` — {len(r['description'])}")
        if not r["h1"]:
            issues["meta — нет H1"].append(f"`{r['path']}`")
        elif len(r["h1"]) > 1:
            issues["meta — несколько H1"].append(f"`{r['path']}` — {len(r['h1'])}")
        if not r["canonical"]:
            issues["нет canonical"].append(f"`{r['path']}`")
        if not r["metrika"]:
            issues["no_counter — нет счётчика Метрики" + (f" {counter}" if counter else "")].append(f"`{r['path']}`")
        if not r["capture"]:
            issues["no_capture — нет формы или кнопки захвата" + (" (по меткам)" if capture else " (нет <form>)")].append(f"`{r['path']}`")
        if r["words"] < 150:
            issues["мало текста — меньше 150 слов (проверить, нужна ли странице выдача)"].append(f"`{r['path']}` — {r['words']}")
        if r["ms"] > 1500:
            issues["медленный ответ — дольше 1,5 с"].append(f"`{r['path']}` — {r['ms']} мс")
    for field, name in (("title", "dup_title — одинаковый title"), ("description", "одинаковый description")):
        c = Counter(r[field] for r in ok if r.get(field))
        for val, n in c.items():
            if n > 1:
                paths = ", ".join(f"`{r['path']}`" for r in ok if r.get(field) == val)
                issues[name].append(f"«{val[:80]}» — {paths}")
    no_schema = [r["path"] for r in ok if not r["schema"]]
    lines = [f"# SEO-аудит {base}", "", f"Дата: {time.strftime('%Y-%m-%d %H:%M')} · страниц из карт: {len(rows)} · отвечают 200: {len(ok)}", "",
             "## Сайт целиком", ""] + [f"- {x}" for x in site + notes]
    if ok:
        lines.append(f"- микроразметка (JSON-LD): есть на {len(ok) - len(no_schema)} из {len(ok)} страниц"
                     + (f"; типы: {', '.join(sorted({t for r in ok for t in r['schema']}))}" if len(no_schema) < len(ok) else ""))
        langs = {r["lang"] for r in ok}
        if None in langs:
            lines.append("- ⚠ у части страниц нет `<html lang>`")
        og = sum(1 for r in ok if r["og"])
        lines.append(f"- Open Graph (`og:title`): {og} из {len(ok)}")
    lines += ["", "## Проблемы", ""]
    if not issues:
        lines.append("Не найдено.")
    for name, items in issues.items():
        lines.append(f"### {name} — {len(items)}")
        lines += [f"- {x}" for x in items[:30]] + ([f"- … и ещё {len(items) - 30}"] if len(items) > 30 else []) + [""]
    lines += ["## Страницы", "", "| Страница | Код | Title (знаков) | Desc | H1 | Слов | Метрика | Захват | мс |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["status"] != 200:
            lines.append(f"| `{r['path']}` | {r['status'] or '—'} | | | | | | | {r['ms']} |")
            continue
        t = (r["title"] or "—").replace("|", "/")
        lines.append(f"| `{r['path']}` | 200 | {t[:60]} ({len(r['title'] or '')}) | {len(r['description'] or '')} | {len(r['h1'])} | "
                     f"{r['words']} | {'да' if r['metrika'] else 'нет'} | {'да' if r['capture'] else 'нет'} | {r['ms']} |")
    lines += ["", "Что делать с каждым видом проблемы — скил `seo-fix` (kinds.md)."]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="SEO-аудит сайта по карте сайта")
    ap.add_argument("site", help="адрес сайта, например https://example.ru")
    ap.add_argument("--limit", type=int, default=300, help="сколько страниц из карт проверить (300)")
    ap.add_argument("--counter", help="номер счётчика Метрики, который должен быть на страницах")
    ap.add_argument("--capture", default="", help="метки захвата через запятую (подстроки HTML); без них — есть ли <form>")
    ap.add_argument("--delay", type=float, default=0.3, help="пауза между запросами, с")
    ap.add_argument("--out", help="файл отчёта (Markdown); без него — в консоль")
    a = ap.parse_args(argv)
    base = a.site.rstrip("/")
    if not re.match(r"https?://", base):
        base = "https://" + base
    host = urllib.parse.urlsplit(base).hostname or ""
    capture = [x.strip() for x in a.capture.split(",") if x.strip()]
    site, robots_body = site_checks(base, host)
    urls, notes = sitemap_urls(base + "/", robots_body)
    foreign = [u for u in urls if not same_host(u, host)]
    urls = [u for u in urls if same_host(u, host)]
    if foreign:
        notes.append(f"в картах адреса чужих хостов: {len(foreign)} (пропущены)")
    if not urls:
        notes.append("в картах нет адресов — проверена только главная")
        urls = [base + "/"]
    if len(urls) > a.limit:
        notes.append(f"проверены первые {a.limit} из {len(urls)} адресов (--limit)")
        urls = urls[:a.limit]
    rows = []
    for i, u in enumerate(urls, 1):
        rows.append(audit_page(u, host, a.counter, capture))
        print(f"  {i}/{len(urls)} {rows[-1]['status']} {rows[-1]['path']}", file=sys.stderr)
        time.sleep(a.delay)
    text = report(base, rows, site, notes, a.counter, capture)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"Отчёт: {a.out}", file=sys.stderr)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
