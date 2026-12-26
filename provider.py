import re, datetime as dt, requests
from urllib.parse import urljoin
import db

def parse_price(s):
    s = re.sub(r"[.,]\d{1,2}(?!\d)\s*\D*$", "", str(s))
    d = re.sub(r"\D", "", s)
    return int(d) if d else None

def parse_date(s):
    try:
        if isinstance(s, (int, float)): d = dt.datetime.fromtimestamp(s/1000 if s > 1e11 else s)
        elif "." in s[:5]: d = dt.datetime.strptime(s[:10], "%d.%m.%Y")
        else: d = dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        return d.isoformat(timespec="minutes")
    except Exception:
        return dt.date.today().isoformat() + "T00:00"

def _get(src, url):
    if src.get("browser"):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(); page = b.new_page()
            page.goto(url, wait_until="networkidle"); html = page.content(); b.close()
        return html
    r = requests.get(url, timeout=20, headers={"User-Agent": "Perekup/0.1"}); r.raise_for_status()
    return r.text

def _rows(src, url):
    if src["mode"] == "json":
        r = requests.get(url, timeout=20); r.raise_for_status(); data = r.json()
        for k in filter(None, src["items_path"].split(".")): data = data[k]
        for x in data:
            yield {k: x.get(v) for k, v in src["fields"].items()}
    else:
        from bs4 import BeautifulSoup
        for el in BeautifulSoup(_get(src, url), "html.parser").select(src["row"]):
            row = {}
            for k, sel in src["selectors"].items():
                css, _, attr = sel.partition("@")
                n = el.select_one(css)
                row[k] = (n.get(attr) if attr else n.get_text(strip=True)) if n else None
            yield row

def refresh(cfg):
    src, server, n = cfg["source"], cfg["server"], 0
    if not src["url"]: return "Укажите URL сайта в настройках"
    url = src["url"].replace("{server}", server)
    for r in _rows(src, url):
        price = parse_price(r.get("price") or "")
        if not r.get("name") or price is None: continue
        if r.get("server") and r["server"].lower() != server.lower(): continue
        r.update(name=r["name"].strip(), price=price, date=parse_date(r.get("date")))
        for k in ("link", "image"):
            if r.get(k): r[k] = urljoin(url, r[k])
        db.upsert(server, r); n += 1
    return f"Обновлено {dt.datetime.now():%H:%M}, записей: {n}" if n else "Ничего не найдено: проверьте селекторы"
