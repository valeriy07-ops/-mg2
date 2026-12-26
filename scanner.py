import os, re, mss, pytesseract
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
    g = g.resize((g.width*3, g.height*3), Image.LANCZOS)
    return pytesseract.image_to_string(g, lang="rus+eng", config="--psm 6", timeout=3)

def screen_price(text):
    num = r"(\d[\d .,]*)"
    for pat in (rf"(?:цена|price|стоимость)\D{{0,4}}{num}", rf"\$ *{num}", rf"{num} *\$"):
        m = re.search(pat, text, re.I)
        if m: return int(re.sub(r"\D", "", m[1]))
    return None

def norm(s): return utils.default_process(s.replace("ё", "е"))

def match(text, names, minimum):
    best = None
    for line in text.splitlines():
        if sum(c.isalpha() for c in line) < 3: continue
        hit = process.extractOne(line, names, scorer=fuzz.token_sort_ratio, processor=norm, score_cutoff=minimum)
        if hit and (not best or hit[1] > best[1]): best = hit
    return best  # (name, score, item_id)

def analyze(img, names, cfg):
    text = ocr(img, cfg["tesseract_cmd"])
    return match(text, names, cfg["match_min"]), screen_price(text)
