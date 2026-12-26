import json, pathlib, sys
BASE = pathlib.Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
PATH = BASE / "config.json"
DEFAULT = {
 "server": "Memphis", "servers": ["Memphis"],
 "source": {
  "mode": "json", "url": "", "items_path": "items",
  "fields": {"name":"name","price":"price","date":"date","link":"url","image":"image","category":"category","server":"server"},
  "row": ".item",
  "selectors": {"name":".title","price":".price","date":".date@datetime","link":"a@href","image":"img@src","category":".category","server":".server"}},
 "interval_min": 15, "fee_percent": 0, "hover_ms": 300, "match_min": 70,
 "region": {"dx": 12, "dy": 12, "w": 420, "h": 180},
 "tesseract_cmd": ""}

def load():
    if not PATH.exists(): save(DEFAULT)
    stored = json.loads(PATH.read_text("utf-8"))
    cfg = {**DEFAULT, **stored}
    cfg["source"] = {**DEFAULT["source"], **stored.get("source", {})}
    servers = cfg.get("servers")
    if not isinstance(servers, list):
        servers = []
    cfg["servers"] = list(dict.fromkeys(str(s).strip() for s in servers if str(s).strip()))
    if not cfg["servers"]:
        cfg["servers"] = [str(cfg.get("server") or DEFAULT["server"])]
    if cfg.get("server") not in cfg["servers"]:
        cfg["server"] = cfg["servers"][0]
    return cfg

def save(c):
    PATH.write_text(json.dumps(c, ensure_ascii=False, indent=2), "utf-8")
