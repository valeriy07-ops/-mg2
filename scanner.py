import os, re, mss, pytesseract
from functools import lru_cache
import config
from PIL import Image, ImageOps, ImageStat
from rapidfuzz import process, fuzz, utils

def grab(x, y, reg):
    with mss.mss() as s:
        shot = s.grab({"left": x+reg["dx"], "top": y+reg["dy"], "width": reg["w"], "height": reg["h"]})
    return Image.frombytes("RGB", shot.size, shot.rgb)

def ocr(img, cmd=""):
    local = config.BASE / "tesseract"
    if not cmd and (local / "tesseract.exe").exists():
        cmd = str(local / "tesseract.exe"); os.environ["TESSDATA_PREFIX"] = str(local / "tessdata")
    if cmd: pytesseract.pytesseract.tesseract_cmd = cmd
    g = ImageOps.grayscale(img)
    if ImageStat.Stat(g).mean[0] < 128: g = ImageOps.invert(g)
    g = g.resize((g.width*2, g.height*2), Image.LANCZOS)
    return pytesseract.image_to_string(g, lang="rus+eng", config="--psm 6", timeout=3)

def screen_price(text):
    num = r"(\d[\d .,]*)"
    for pat in (rf"(?:цена|price|стоимость)\D{{0,4}}{num}", rf"\$ *{num}", rf"{num} *\$"):
        m = re.search(pat, text, re.I)
        if m: return int(re.sub(r"\D", "", m[1]))
    return None

def norm(s): return utils.default_process(s.replace("ё", "е"))

@lru_cache(maxsize=2)
def _search_index(entries):
    candidates = []
    labels = {}
    for iid, name in entries:
        normalized = norm(name)
        if normalized:
            candidates.append(normalized)
            labels.setdefault(normalized, []).append((name, iid))
    return tuple(candidates), labels

def match(text, names, minimum):
    candidates, labels = _search_index(tuple(names.items()))
    best = None
    for line in text.splitlines():
        if sum(c.isalpha() for c in line) < 3: continue
        hit = process.extractOne(norm(line), candidates, scorer=fuzz.token_sort_ratio, score_cutoff=minimum)
        if hit and (not best or hit[1] > best[1]):
            matches = labels[hit[0]]
            name = matches[0][0]
            iid = matches[0][1] if len(matches) == 1 else None
            best = (name, hit[1], iid)
    return best

def analyze(img, names, cfg):
    text = ocr(img, cfg["tesseract_cmd"])
    return match(text, names, cfg["match_min"]), screen_price(text)
