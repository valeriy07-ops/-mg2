import datetime as dt
import json
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from soupsieve.util import SelectorSyntaxError

import db
import wiki_images


class CatalogError(Exception):
    """A user-actionable catalog import error."""


class CatalogNetworkError(CatalogError):
    pass


class UnsupportedPageError(CatalogError):
    pass


class VerificationRequiredError(CatalogError):
    pass


CHALLENGE_MARKERS = (
    "captcha",
    "verify you are human",
    "checking your browser",
    "browser verification",
    "security check",
    "cloudflare",
    "cf-chl-",
    "проверка браузера",
    "подтвердите, что вы человек",
    "проверка безопасности",
)
MAJESTIC_SERVER_IDS = tuple(f"RU{i}" for i in range(1, 20))
MAJESTIC_URL_TEMPLATE = "https://majestic.market/{server}/clothes"


def parse_price(s):
    s = re.sub(r"[.,]\d{1,2}(?!\d)\s*\D*$", "", str(s))
    d = re.sub(r"\D", "", s)
    return int(d) if d else None


def parse_date(s):
    try:
        if isinstance(s, (int, float)):
            d = dt.datetime.fromtimestamp(s / 1000 if s > 1e11 else s)
        elif "." in s[:5]:
            d = dt.datetime.strptime(s[:10], "%d.%m.%Y")
        else:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        return d.isoformat(timespec="minutes")
    except Exception:
        return dt.date.today().isoformat() + "T00:00"


def _get(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise UnsupportedPageError("Укажите полный HTTP(S) URL каталога.")
    try:
        response = requests.get(url, timeout=20, headers={"User-Agent": "Perekup/0.1"})
    except requests.exceptions.RequestException as exc:
        raise CatalogNetworkError(f"Сетевая ошибка при загрузке каталога: {exc}") from exc

    body = response.text
    lowered = body.lower()
    if any(marker in lowered for marker in CHALLENGE_MARKERS) or response.status_code in (401, 403, 429):
        raise VerificationRequiredError(
            "Каталог требует проверки браузера или ограничивает автоматический доступ. "
            "Обход проверок не выполняется; используйте открытый API или экспорт."
        )
    if response.status_code >= 400:
        raise CatalogNetworkError(f"Сайт вернул HTTP {response.status_code} при загрузке каталога.")
    return body


def _rows(src, url):
    mode = src.get("mode", "json")
    if mode == "majestic":
        parsed = urlparse(url)
        server = parsed.path.strip("/").split("/")[0] if parsed.path else ""
        if (server not in MAJESTIC_SERVER_IDS or parsed.scheme != "https"
                or parsed.netloc.lower() != "majestic.market"
                or parsed.path != f"/{server}/clothes" or parsed.query or parsed.fragment):
            raise UnsupportedPageError(
                "Для источника Majestic Market используйте адрес "
                "https://majestic.market/{server}/clothes и сервер RU1–RU19."
            )
        soup = BeautifulSoup(_get(url), "html.parser")
        payload = None
        for script in soup.find_all("script"):
            script_text = script.string or script.get_text()
            marker = re.search(r"window\.__DATA__\s*=", script_text)
            if not marker:
                continue
            start = script_text.find("{", marker.end())
            if start < 0:
                break
            depth, in_string, escaped = 0, False, False
            for index in range(start, len(script_text)):
                char = script_text[index]
                if in_string:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_string = False
                    continue
                if char == '"':
                    in_string = True
                elif char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            payload = json.loads(script_text[start:index + 1])
                        except json.JSONDecodeError as exc:
                            raise UnsupportedPageError(
                                "Встроенные данные Majestic Market имеют неверный формат JSON."
                            ) from exc
                        break
            break
        if not isinstance(payload, dict):
            raise UnsupportedPageError("На странице не найдены данные window.__DATA__ для каталога.")
        data = payload.get("data")
        if (payload.get("serverId") != server or not isinstance(data, dict)
                or data.get("serverId") != server or not isinstance(data.get("clothesStatistics"), list)):
            raise UnsupportedPageError(
                f"Встроенные данные Majestic Market не содержат корректный список одежды для {server}."
            )
        grouped = {}
        for item in data["clothesStatistics"]:
            if not isinstance(item, dict):
                continue
            name = item.get("itemName")
            price = item.get("averagePrice")
            if not isinstance(name, str) or not name.strip() or parse_price(price) is None:
                continue
            identifier = ", ".join(
                f"{key}={item[key]}" for key in ("component", "drawable", "texture", "gender", "isProp")
                if key in item
            )
            name = name.strip()
            row = grouped.setdefault(name, {
                "weighted_price": 0, "weight": 0, "min_price": None, "max_price": None,
                "sold_count": 0, "identifiers": [],
            })
            sold_count = parse_price(item.get("soldCount")) or 0
            weight = sold_count or 1
            row["weighted_price"] += parse_price(price) * weight
            row["weight"] += weight
            min_price = parse_price(item.get("minPrice"))
            max_price = parse_price(item.get("maxPrice"))
            if min_price is not None:
                row["min_price"] = min_price if row["min_price"] is None else min(row["min_price"], min_price)
            if max_price is not None:
                row["max_price"] = max_price if row["max_price"] is None else max(row["max_price"], max_price)
            row["sold_count"] += sold_count
            if identifier and identifier not in row["identifiers"]:
                row["identifiers"].append(identifier)
            clothing_id = tuple(item.get(key) for key in wiki_images.IDENTIFIER_FIELDS)
            if all(isinstance(value, int) and not isinstance(value, bool) for value in clothing_id):
                if clothing_id not in row.setdefault("wiki_ids", []):
                    row["wiki_ids"].append(clothing_id)
        for name, row in grouped.items():
            identifiers = row["identifiers"]
            identifier_text = "; ".join(identifiers)
            category = f"ID: {identifier_text}" if len(identifiers) == 1 else (
                f"Вариантов: {len(identifiers)}; ID: {identifier_text}" if identifiers else None
            )
            yield {
                "name": name,
                "price": round(row["weighted_price"] / row["weight"]),
                "date": db.now(),
                "server": server,
                "link": url,
                "category": category,
                "min_price": row["min_price"],
                "max_price": row["max_price"],
                "sold_count": row["sold_count"],
                "_wiki_ids": row.get("wiki_ids", []),
            }
        return
    if mode == "json":
        try:
            data = json.loads(_get(url))
        except json.JSONDecodeError as exc:
            raise UnsupportedPageError("Ответ не является корректным JSON. Проверьте формат каталога.") from exc
        items_path = src.get("items_path", "")
        fields = src.get("fields", {})
        if not isinstance(items_path, str) or not isinstance(fields, dict):
            raise UnsupportedPageError("Параметры JSON items_path и fields настроены неверно.")
        try:
            for key in filter(None, items_path.split(".")):
                data = data[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise UnsupportedPageError("Путь items_path не найден в JSON-ответе.") from exc
        if not isinstance(data, list):
            raise UnsupportedPageError("По указанному items_path ожидался список товаров.")
        for item in data:
            if not isinstance(item, dict):
                raise UnsupportedPageError("Список JSON должен содержать объекты товаров.")
            yield {key: item.get(source_key) for key, source_key in fields.items()}
        return

    if mode != "html":
        raise UnsupportedPageError(f"Неподдерживаемый формат каталога: {mode}. Выберите JSON или HTML.")

    try:
        soup = BeautifulSoup(_get(url), "html.parser")
        selector = src.get("row", "")
        selectors = src.get("selectors", {})
        if not isinstance(selector, str) or not isinstance(selectors, dict):
            raise UnsupportedPageError("HTML-селекторы row и selectors настроены неверно.")
        elements = soup.select(selector) if selector else []
        for element in elements:
            row = {}
            for key, selector_spec in selectors.items():
                if not isinstance(selector_spec, str):
                    raise UnsupportedPageError("HTML-селекторы должны быть строками.")
                css, _, attr = selector_spec.partition("@")
                node = element.select_one(css)
                row[key] = (node.get(attr) if attr else node.get_text(strip=True)) if node else None
            yield row
    except CatalogError:
        raise
    except SelectorSyntaxError as exc:
        raise UnsupportedPageError(f"Некорректный HTML-селектор: {exc}") from exc


def refresh(cfg):
    src, server, count = cfg["source"], cfg["server"], 0
    if not src.get("url"):
        return "Укажите URL каталога в настройках"
    if src.get("mode") == "majestic" and server not in MAJESTIC_SERVER_IDS:
        raise UnsupportedPageError("Источник Majestic Market поддерживает серверы RU1–RU19.")
    url = src["url"].replace("{server}", server)
    imported = []
    rows = _rows(src, url)
    for row in rows:
        price = parse_price(row.get("price") or "")
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or price is None:
            continue
        if row.get("server") and str(row["server"]).casefold() != server.casefold():
            continue
        row.update(name=name.strip(), price=price, date=parse_date(row.get("date") or ""))
        for key in ("link", "image"):
            if row.get(key):
                row[key] = urljoin(url, row[key])
        imported.append(row)
    photo_warning = None
    image_index = {}
    if src.get("mode") == "majestic":
        image_index, photo_warning = wiki_images.load_catalog()
        target_ids = set()
        for row in imported:
            item_ids = row.pop("_wiki_ids", [])
            target_ids.update(item_ids)
            for identifier in item_ids:
                if identifier in image_index:
                    row["image"] = image_index[identifier]
                    break
    count = len(imported)
    if imported:
        db.upsert_many(server, imported)
    if count:
        message = f"Обновлено {dt.datetime.now():%H:%M}, записей: {count}"
        if src.get("mode") == "majestic":
            image_count = sum(bool(row.get("image")) for row in imported)
            matched_ids = target_ids.intersection(image_index)
            message += f", фото товаров: {image_count}/{count}, ID фото: {len(matched_ids)}/{len(target_ids)}"
            if photo_warning:
                message += f"; {photo_warning}"
        return message
    raise UnsupportedPageError(
        "Не найдены товары с названием и ценой. Проверьте формат ответа и поля/селекторы каталога."
    )
