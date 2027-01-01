"""SQLite store: listings, price events, FX, and the news rollups."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

import yaml

from .config import AUCTION_SNIPE_H, DB_PATH, MIN_VRAM
from .model import Candidate

_SCHEMA = """
CREATE TABLE IF NOT EXISTS listings(
  key TEXT PRIMARY KEY,            -- source:ext_id
  source TEXT, ext_id TEXT, url TEXT, title TEXT,
  price REAL, currency TEXT, usd REAL, prev_usd REAL,
  region TEXT, country TEXT, condition TEXT, stock TEXT,
  evidence TEXT, catalog_id TEXT, product TEXT, vram INTEGER, fp4 TEXT,
  usd_per_gb REAL, matched INTEGER,
  first_seen REAL, last_seen REAL, last_price_change REAL,
  hits INTEGER DEFAULT 1, raw TEXT
);
CREATE TABLE IF NOT EXISTS price_events(
  key TEXT, ts REAL, usd REAL, prev_usd REAL
);
CREATE TABLE IF NOT EXISTS fx(
  day TEXT, base TEXT, rates TEXT, ts REAL, PRIMARY KEY(day, base)
);
CREATE INDEX IF NOT EXISTS ix_seen ON listings(last_seen);
CREATE INDEX IF NOT EXISTS ix_first ON listings(first_seen);
-- one row per listing per day it was seen alive: the raw material for
-- any trend query (by make/model, source, ship class, condition...)
CREATE TABLE IF NOT EXISTS sightings(
  day TEXT, key TEXT, make TEXT, model TEXT, units INTEGER,
  vram_unit INTEGER, vram_total INTEGER, fp TEXT, usd REAL,
  landed_usd REAL, landed_per_gb REAL, ship TEXT, source TEXT,
  country TEXT, condition TEXT, needs TEXT,
  PRIMARY KEY(day, key)
);
CREATE INDEX IF NOT EXISTS ix_sight_model ON sightings(make, model, day);
CREATE TABLE IF NOT EXISTS verdicts(
  key TEXT PRIMARY KEY, title TEXT, ok INTEGER, units INTEGER,
  vram_total INTEGER, reason TEXT, model TEXT, ts REAL
);
"""

# columns added by the 2026-10 overhaul; ALTERed onto older databases
_NEW_COLS = (("ship", "TEXT"), ("landed_usd", "REAL"), ("landed_per_gb", "REAL"),
             ("units", "INTEGER"), ("verdict", "TEXT"), ("needs", "TEXT"),
             ("make", "TEXT"), ("model", "TEXT"), ("vram_unit", "INTEGER"),
             # item-page check (pagecheck.py): the search card is not the offer
             ("page_ts", "REAL"), ("page_ok", "INTEGER"), ("page_note", "TEXT"),
             ("page_usd", "REAL"), ("page_src_price", "REAL"),
             # 1 when the title is a whole PC/server filed under its GPU
             ("whole", "INTEGER"),
             # 1 when the row is a pure auction closing inside the snipe
             # window: a snipe lead, kept off every board price surface
             ("snipe", "INTEGER"))

_CATALOG_PATH = Path(__file__).parent / "catalog.yaml"


def connect(path=DB_PATH) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # the hourly crawl, a manual verify/rematch and the gate all write here;
    # wait out a neighbour's commit instead of failing at the 5 s default
    db = sqlite3.connect(path, timeout=30.0)
    db.row_factory = sqlite3.Row
    db.executescript(_SCHEMA)
    have = {r[1] for r in db.execute("PRAGMA table_info(listings)")}
    for col, typ in _NEW_COLS:
        if col not in have:
            db.execute(f"ALTER TABLE listings ADD COLUMN {col} {typ}")
    db.commit()
    return db


def load_catalog(path=_CATALOG_PATH):
    return yaml.safe_load(Path(path).read_text())


def eff_floor(entry, title):
    """The family's scam floor for THIS title: floor_usd, corrected by the
    floor_overrides a family declares for a cheaper variant that shares its
    patterns (Quadro RTX 6000 24GB / Titan RTX trade under the 48GB's floor).
    Every floor decision must come through here - the gate once vetoed 150
    real 24GB Turing cards because it read floor_usd raw (2026-12-01)."""
    if not entry or not entry.get("floor_usd"):
        return None
    for fpat, fval in entry.get("floor_overrides") or ():
        if re.search(fpat, (title or "").lower()):
            return fval
    return entry["floor_usd"]


_WORD_COUNTS = {"dual": 2, "twin": 2, "triple": 3, "quad": 4}

# buyer's ads masquerading as listings: the number on them is an ask, not
# something you can pay
WANTED_RE = re.compile(
    r"\b(wanted|wanting|looking for|seeking|hunting|ankauf)\b|"
    r"\bwir kaufen\b|^[^\w]{0,3}suche\b|"
    r"مطلوب|أبحث|ابحث|نبحث|نريد|اريده", re.I)

# accessory/part titles that match a GPU pattern but are not the card
ACCESSORY_RE = re.compile(
    r"water\s?block|backplate|bracket|shroud|riser|riserless|schematic|"
    r"thermal pad|\bfan\b|cooler|heatsink|\bcable\b|adapter|sleeve|"
    r"\bcase\b|\bpsu\b|\bmb\b|motherboard|repair|donor|\bshell\b|"
    r"shaper|\bstand\b|holder|\bport|liquid \b|water\s?cool|"
    # bridge accessories: the A4500 family keeps NVLink in its titles (the
    # card has NVLink), so the bridge itself is filtered here, not per-family.
    # A pile listing ("2x RTX 3090 ... + NVLink Bridge") sells cards, so the
    # anchored lookahead spares anything naming a card count.
    r"^(?!.*\b\d+\s*x\b).*\b(?:nvlink|sli)\s*bridges?\b", re.I)

# editorial pages the discovery adapter trips over: buyer's guides, FAQ,
# "vs" explainers. A listing is a thing you can buy; a question is not.
ARTICLE_RE = re.compile(
    r"\?$|^(who|what|why|how|can you|should you|is the|are the)\b|"
    r"\bfaq\b|\bvs\.?\s|\balternatives?\b|^best\s|^top\s+\d|compar(?:e|ison|ed)", re.I)


# How a listing reaches Oman, and what that adds. A fixed courier/freight
# allowance plus duty+VAT as a fraction of the goods. Deliberately
# conservative: a cheap card that needs a forwarder must beat a local one
# after the forwarder, or it is not cheap.
#   om     seller is in Oman (meet / local courier)
#   gcc    GCC seller: courier + 5% VAT at the border
#   intl   seller ships internationally (AliExpress, DHgate, Alibaba, eBay GSP)
#   fwd    domestic-only seller abroad -> parcel forwarder to Muscat
#   proxy  Japanese auctions through a proxy buyer (Buyee/ZenMarket)
SHIP_COST = {"om": (0, 0.0), "gcc": (40, 0.05), "intl": (80, 0.10),
             "fwd": (160, 0.10), "proxy": (140, 0.10)}
GCC = {"sa", "ae", "kw", "bh", "qa"}


def ship_class(source: str, country: str, meta: dict) -> str:
    if meta.get("ship"):
        return meta["ship"]
    c = (country or "").lower()
    if c == "om":
        return "om"
    if c in GCC:
        return "gcc"
    if source in ("aliexpress", "dhgate", "alibaba", "ebay", "amazon", "tenstorrent"):
        return "intl"
    if source in ("yahoojp",):
        return "proxy"
    return "fwd"


def landed(usd: float, ship: str) -> float:
    fixed, duty = SHIP_COST.get(ship, SHIP_COST["fwd"])
    return round(usd * (1 + duty) + fixed, 2)


def gpu_count(title: str) -> int:
    """"4x RTX 5090" / "quad 5090" workstations: the price is for the pile,
    so the pile's VRAM is what $/GB must divide by."""
    t = title.lower().replace("\u00d7", "x")
    # Japanese multi-card lots: "2枚セット" (2-piece set) names the pile.
    # "1枚" is a single card and must stay 1.
    m = re.search(r"(\d{1,2})\s*枚", t)
    if m and int(m.group(1)) > 1:
        return int(m.group(1))
    # "pcs"/"pieces"/"units", never a bare "pc" ("WIFI 7 PC" is a computer)
    # and never stock ("4 UNITS AVAILABLE" sells them one at a time)
    m = re.search(r"\b(\d{1,2})\s*(?:pcs\b|pieces?\b|units?\b)"
                  r"(?!\s*(?:avail|in\s*stock|left|ready))", t)
    if m:
        return int(m.group(1))
    # "4x NVIDIA Quadro RTX 6000" / "8x Intel Gaudi 2": a brand and up to two
    # descriptor words may sit between the count and the hardware word, and the
    # hardware word must not be a storage size ("4x 480GB SSD RTX 4090" is one
    # card and four drives, and gpu_count must not call that a 4-way pile)
    m = re.search(r"\b(\d)\s*x\s*(?:(?:nvidia|asus|msi|gigabyte|pny|zotac|intel|amd)"
                  r"\s+)?(?:[a-z]{3,12}\s+){0,2}?(?:rtx|geforce|tesla|quadro|gaudi"
                  r"|instinct|mi\d{2,3}|\d{3,4}(?![a-z0-9]))", t)
    if m:
        return int(m.group(1))
    for word, n in _WORD_COUNTS.items():
        # "Dual PCI-E x16" is an interface, "dual" only counts GPUs when a
        # GPU word rides next to it ("dual RTX 3090", "2x GPU", "quad 4090")
        if re.search(rf"\b{word}\b[^.,;]{{0,24}}?(rtx|gtx|gpu|tesla|mi\d|3090|4090"
                     rf"|5090|2080|a?100\b|card|gpu|accelerator)", t):
            return n
    return 1


# a title naming a portable machine is a laptop ad, not a discrete-card ad;
# Arabic is what the Oman listings use. Families that ARE laptop/box products
# (their whole point is the chip inside a laptop) opt out via laptop_ok.
LAPTOP_RE = re.compile(
    r"\b(laptop|notebook|ultrabook)\b|لاب ?توب|لاب توب|حاسب ?محمول|"
    r"ماك ?بوك|\bmacbook\b|gaming ?laptop|"
    # mobile workstations: "ThinkPad P16 ... RTX Pro 4000, 64GB" is a laptop
    # GPU next to system RAM, not a 64 GB desktop card
    r"\bthinkpad\b|\bzbook\b|\bpro\s*max\s*1[468]\b|\bprecision\s*7[67]\d0\b|"
    r"\bw?q?uxga\b|\b1[4-8](?:\.\d)?\s*(?:\"|”|''|inch\b)", re.I)
LAPTOP_OK = {"macbook", "strixhalo", "gorgonhalo", "dgxspark", "rtxspark",
             "jetsonthor", "orin64"}

# A complete machine filed under the graphics card inside it. A "$2,300 XIDAX
# Gaming R9 9950X3D + RTX 5090 + 4TB SSD" is real hardware at a real price, but
# it is not what a 32GB card costs, and 12% of verified rows in card families
# were of this kind (2026-12-01). Loose words cannot work: card titles
# keyword-stuff "AI Workstation", "GPU Server Desktop" and "Desktop" freely (~18
# ordinary RTX 3090 cards do). What does hold up is a named CPU, an OEM machine
# line, or an explicit machine form factor.
MACHINE_RE = re.compile(
    # a named CPU: a card listing has no business naming one
    r"core\s*i[3579][\s-]|core\s*ultra\s*[3579]|ultra\s*[579]\s*\d{3}"
    r"|\bi[3579][\s-]\d{4}|\br[3579][\s-]\d{4}|ryzen\s*[3579][\s-]?\d{3,4}"
    r"|threadripper|\bxeon\b|\bepyc\b"
    # bare modern CPU models: German/AE setup ads name the chip without a
    # brand word ("9950X3D 64GB DDR5", "Astra 9800 X3D"); none of these
    # tokens is a GPU SKU (7900x/7900xt stay apart by the \b after x)
    r"|\b(?:9[68]00\s*x3d|99[05]0\s*x3d|7950\s*x3d|14900[kf]?|285k|265k|"
    r"9700x|7950x|7900x|5800x3d)\b"
    # an OEM machine line or a system integrator
    r"|poweredge|thinkstation|galleria|precision\s*\d{3,4}|\bz\d\s?g\d|\bz2\s?mini\b"
    r"|legion\s*t\d|alienware|eluktronics|erazer|magicstr|mastercase"
    r"|supermicro\s*\d|sys-\d|inspur|uniserver"
    # an explicit machine word. NOT "AI Workstation" or "Desktop" alone: card
    # titles keyword-stuff those (~18 ordinary RTX 3090 cards do). The (?![a-z])
    # after "pc" is load-bearing: "Desktop PCI Express" is not a desktop PC, and
    # read that way it ate two live RTX PRO 6000 Blackwell 96GB cards.
    r"|desktop\s*pc(?![a-z])|gaming[\s-]*(?:pc(?![a-z])|desk|owy)|sff\s*pc(?![a-z])"
    r"|tower\s*pc(?![a-z])|mini\s*pc(?![a-z])|workstation\s*pc(?![a-z])"
    r"|gaming\s*computer|komputer|zestaw|quietbox"
    r"|じどpc|デスクトップ|ゲーミング\s*(?:pc|デスク)", re.I)
# ... unless it says what it is. AliExpress and Yahoo sellers stuff "Gaming Pc"
# and "Desktop PC" into ordinary card listings ("Hot Sale RTX 2080Ti 22g Gaming
# Pc GeForce Rtx2080 Graphics Card"), and that veto is what keeps real cards on
# their family's price line.
CARD_NOUN_RE = re.compile(
    r"graphic\s*s?\s*card|graphics?\s*card|video\s*card|vga\s*card"
    r"|gpu\s*card|accelerator\s*card|\u30b0\u30e9\u30d5\u30a3\u30c3\u30af.*?\u30ab\u30fc\u30c9"
    r"|\u30b0\u30e9\u30d5\u30a3\u30c3\u30af\u30dc\u30fc\u30c9|\u30ab\u30fc\u30c9\u5358\u4f53", re.I)
MACHINE_OK = {"dgxspark", "strixhalo", "gorgonhalo", "macbook", "macmini",
              "macstudio", "jetsonthor", "orin64", "rtxspark"}


def is_machine(entry, title: str | None) -> bool:
    """True when this row is a PC/server rather than the card it names."""
    if not entry or entry["id"] in MACHINE_OK:
        return False
    t = title or ""
    return bool(MACHINE_RE.search(t)) and not CARD_NOUN_RE.search(t)


def match_catalog(title: str, catalog) -> tuple[dict, int] | tuple[None, None]:
    """First catalog entry whose patterns hit the title wins. VRAM can be
    corrected by vram_overrides (a 512 GB Mac Studio is not a 96 GB one)
    and by the GPU count of multi-card workstations. A second pass tries
    `loose` patterns: deliberate misspellings, multilingual names and the
    vendor-typo forms observed in real listings (NVDIA, TESLAs, Redeon)."""
    t = title.lower()
    laptop = bool(LAPTOP_RE.search(t))

    def hit(entry) -> tuple[dict, int] | None:
        if any(re.search(r, t) for r in entry.get("reject") or ()):
            return None  # e.g. "Tesla P100" is not a Tenstorrent p100
        if laptop and entry["id"] not in LAPTOP_OK:
            return None  # "لابتوب RTX 5090" is a laptop, not the desktop card
        for pat in list(entry["patterns"]) + list(entry.get("loose") or ()):
            if re.search(pat, t):
                vram = entry.get("vram", 0)
                for vpat, vval in entry.get("vram_overrides") or ():
                    if re.search(vpat, t):
                        vram = vval
                        break
                return entry, vram * gpu_count(title)
        return None

    # strict names first across ALL families, then typos: a loose tesla m40
    # must never steal a title that names a strict Tesla M40's bigger sibling
    for entry in catalog:
        if (r := hit(entry)) and any(re.search(p, t) for p in entry["patterns"]):
            return r
    for entry in catalog:
        if (r := hit(entry)):
            return r
    return None, None


class Store:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def upsert(self, c: Candidate, catalog) -> None:
        if WANTED_RE.search(c.title or ""):
            return
        entry, vram = match_catalog(c.title, catalog)
        floor_v = entry.get("min_vram", MIN_VRAM) if entry else MIN_VRAM
        matched = entry is not None and vram is not None and vram >= floor_v
        if matched and ACCESSORY_RE.search(c.title or ""):
            return  # "$240 RTX 5090" is a water block, not a card
        if matched and ARTICLE_RE.search(c.title or ""):
            return
        key = f"{c.source}:{c.ext_id}"
        old = self.db.execute(
            "SELECT usd, hits, last_price_change, currency, title, verdict, "
            "vram, units, catalog_id, price, page_usd, page_src_price "
            "FROM listings WHERE key=?", (key,)).fetchone()
        # the gate judged a title AS a family: a catalog edit that moves the
        # title elsewhere (Strix box out of GB10, 2x 3090 out of the 48GB
        # mod) voids that judgement, so it is re-gated, never inherited
        gated = old is not None and old["verdict"] == "yes" \
            and old["title"] == c.title and old["vram"] \
            and old["catalog_id"] == (entry["id"] if entry else None)
        if gated:  # the legitimacy gate read this exact title: keep its VRAM
            vram = old["vram"]
        now = time.time()
        usd = None
        if c.price and c.currency:
            usd = self.to_usd(c.price, c.currency)
            if usd is None:  # fx missing: keep the candidate, price stays raw
                c.meta["fx_pending"] = True
        if usd is None and old:
            usd = self.to_usd(c.price, c.currency) if c.price else old["usd"]
        # the item page priced the option the title names (a 128GB SKU, not
        # the 64GB the search card quotes): hold it while the card is unchanged
        page_held = bool(old and old["page_usd"] and c.price is not None
                         and old["page_src_price"] == c.price)
        if page_held:
            usd = old["page_usd"]
        prev_usd = old["usd"] if old else None
        change = old["last_price_change"] if old else None
        if usd and prev_usd and abs(usd - prev_usd) / prev_usd > 0.005:
            change = now
            self.db.execute(
                "INSERT INTO price_events(key,ts,usd,prev_usd) VALUES(?,?,?,?)",
                (key, now, usd, prev_usd))
        elif old is None:
            change = now
        if old and usd is None:
            usd = prev_usd  # a re-sighted listing keeps its known conversion
        units = (old["units"] if gated else gpu_count(c.title)) if matched else None
        ship = ship_class(c.source, c.country, c.meta)
        land = landed(usd, ship) if usd else None
        per_gb = round(usd / vram, 2) if usd and matched else None
        if per_gb is not None and per_gb > 5000:
            # nothing real is $5k/GB; that's a mis-parsed currency
            matched = 0
            per_gb = None
        floor = eff_floor(entry, c.title)
        if matched and usd and floor and usd / (units or 1) < floor:
            # below the floor it is a fake listing or a parts/scrap price
            matched = 0
            per_gb = None
        whole = 1 if matched and is_machine(entry, c.title) else 0
        # a pure auction closing inside the snipe window is a lead, not a
        # street price: it leaves every board surface and the wall shows it
        # in its own lane with the clock and the discount
        meta = c.meta or {}
        end = meta.get("end")
        snipe = 1 if (matched and end and not meta.get("bin")
                      and 0 < end - now < AUCTION_SNIPE_H * 3600) else 0
        self.db.execute("""
          INSERT INTO listings(key,source,ext_id,url,title,price,currency,usd,prev_usd,
            region,country,condition,stock,evidence,catalog_id,product,vram,fp4,
            usd_per_gb,matched,first_seen,last_seen,last_price_change,hits,raw,
            ship,landed_usd,landed_per_gb,units,whole,snipe)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(key) DO UPDATE SET
            title=excluded.title, url=excluded.url, price=excluded.price, currency=excluded.currency,
            usd=excluded.usd, prev_usd=excluded.prev_usd, condition=excluded.condition,
            stock=excluded.stock, evidence=excluded.evidence,
            catalog_id=excluded.catalog_id, product=excluded.product,
            vram=excluded.vram, fp4=excluded.fp4, matched=excluded.matched,
            usd_per_gb=excluded.usd_per_gb,
            last_seen=excluded.last_seen, last_price_change=excluded.last_price_change,
            hits=hits+1, raw=excluded.raw, ship=excluded.ship,
            landed_usd=excluded.landed_usd, landed_per_gb=excluded.landed_per_gb,
            units=excluded.units, whole=excluded.whole, snipe=excluded.snipe,
            verdict=CASE WHEN listings.title=excluded.title
                         AND listings.catalog_id IS excluded.catalog_id
                         THEN listings.verdict END,
            page_ts=CASE WHEN listings.price IS excluded.price
                          AND listings.title=excluded.title
                         THEN listings.page_ts END,
            page_ok=CASE WHEN listings.price IS excluded.price
                          AND listings.title=excluded.title
                         THEN listings.page_ok END
        """, (key, c.source, c.ext_id, c.url, c.title, c.price, c.currency, usd,
              prev_usd, c.region, c.country, c.condition, c.stock, c.evidence,
              entry["id"] if matched else (entry["id"] if entry else None),
              entry["name"] if matched else None, vram if matched else None,
              entry["fp"] if matched else None, per_gb, 1 if matched else 0,
              now, now, change, (old["hits"] + 1) if old else 1,
              json.dumps(c.meta, ensure_ascii=False),
              ship, land, round(land / vram, 2) if land and matched else None,
              units, whole, snipe))
        self.db.commit()

    def to_usd(self, amount: float, cur: str) -> float | None:
        if cur == "USD":
            return round(amount, 2)
        rates = current_rates(self.db)
        rate = rates.get(cur) if rates else None
        return round(amount / rate, 2) if rate else None

    # ---- views for the export ----

    def rematch(self, catalog, hours: float = 72.0) -> dict[str, int]:
        """Re-run the matcher over live rows after a catalog edit, without
        touching last_seen/hits (a sweep does that). A row whose family
        changes, or that matches for the first time, is re-gated; a single
        unit whose override now reads LESS memory than the gate stored
        (Thor T4000 is 64 GB, not 128) is re-gated too. Rows the matcher
        no longer accepts (laptops, sub-floor) leave the board."""
        cut = time.time() - hours * 3600
        n = {"moved": 0, "new": 0, "dropped": 0, "shrunk": 0}
        for i, r in enumerate(self.db.execute(
                "SELECT key, title, usd, landed_usd, catalog_id, matched, vram, "
                "units, verdict, whole FROM listings WHERE last_seen>?",
                (cut,)).fetchall()):
            if i % 200 == 199:
                self.db.commit()  # short write locks: a crawl may be upserting
            title = r["title"] or ""
            if WANTED_RE.search(title):
                continue
            entry, vram = match_catalog(title, catalog)
            ok = entry is not None and vram is not None \
                and vram >= entry.get("min_vram", MIN_VRAM) \
                and not ACCESSORY_RE.search(title) and not ARTICLE_RE.search(title)
            same = entry is not None and entry["id"] == r["catalog_id"]
            # the gate's unit count beats the regex for a family it judged
            units = (r["units"] or 1) if same and r["verdict"] == "yes" \
                else gpu_count(title)
            if ok and r["usd"]:
                floor = eff_floor(entry, title)
                ok = floor is None or r["usd"] / units >= floor
            if ok and r["usd"] and r["usd"] / vram > 5000:
                ok = False  # mis-parsed currency, as in upsert
            whole = 1 if ok and is_machine(entry, title) else 0
            if (r["whole"] or 0) != whole:
                self.db.execute("UPDATE listings SET whole=? WHERE key=?",
                                (whole, r["key"]))
            new_id = entry["id"] if entry else None
            if not ok:
                if r["matched"]:
                    self.db.execute(
                        "UPDATE listings SET matched=0, catalog_id=?, "
                        "usd_per_gb=NULL, landed_per_gb=NULL WHERE key=?",
                        (new_id, r["key"]))
                    n["dropped"] += 1
                continue
            moved = new_id != r["catalog_id"]
            fresh = not r["matched"]
            # only when an override fired (T4000 = 64): a gate that reads more
            # than the family default on its own is not a catalog change, and
            # re-gating it every rematch just buys the same answer again
            overridden = vram != entry.get("vram", 0) * gpu_count(title)
            shrunk = (not moved and not fresh and overridden
                      and (r["units"] or 1) <= 1 and r["vram"] and vram < r["vram"])
            if not (moved or fresh or shrunk):
                continue
            self.db.execute(
                "UPDATE listings SET catalog_id=?, product=?, fp4=?, matched=1, "
                "vram=?, units=?, verdict=NULL, usd_per_gb=?, landed_per_gb=? "
                "WHERE key=?",
                (new_id, entry["name"], entry["fp"], vram, units,
                 round(r["usd"] / vram, 2) if r["usd"] else None,
                 round(r["landed_usd"] / vram, 2) if r["landed_usd"] else None,
                 r["key"]))
            n["moved" if moved else "new" if fresh else "shrunk"] += 1
        self.db.commit()
        return n

    def mark_machines(self, catalog, hours: float = 24 * 45) -> int:
        """Stamp listings.whole over a window wider than the trend series.

        rematch() only covers the board's 72 h and voids the verdict of every
        row it moves, so it is the wrong tool for a flag: a machine the crawler
        stopped seeing keeps whole=NULL, which reads as "card", and one dead
        8x-Gaudi server pinned that family's line at $12,500 and reported a
        -86% week that never happened (2026-12-01). This touches nothing but
        the flag, so re-run it after any change to MACHINE_RE."""
        cut = time.time() - hours * 3600
        n = 0
        rows = self.db.execute(
            "SELECT key, title, whole FROM listings WHERE matched=1 AND last_seen>?",
            (cut,)).fetchall()
        for i, r in enumerate(rows):
            if i % 500 == 499:
                self.db.commit()  # short write locks: a crawl may be upserting
            if WANTED_RE.search(r["title"] or ""):
                continue  # a wanted ad is not a machine either
            whole = 1 if is_machine(match_catalog(r["title"] or "", catalog)[0],
                                    r["title"]) else 0
            if (r["whole"] or 0) != whole:
                self.db.execute("UPDATE listings SET whole=? WHERE key=?",
                                (whole, r["key"]))
                n += 1
        self.db.commit()
        return n

    def active(self, hours: float = 72.0) -> list[sqlite3.Row]:
        """Buyable now: matched, seen by a sweep in the last 72h, BLESSED by
        the legitimacy gate, ranked by landed $/GB in Oman. Unjudged rows are
        deliberately absent: the board's whole claim is "verified", and an
        empty board when the gate dies is a visible failure, while showing
        unjudged rows (as COALESCE(verdict,'')!='no' did) is a silent one."""
        cut = time.time() - hours * 3600
        return self.db.execute(
            "SELECT * FROM listings WHERE matched=1 AND last_seen>? "
            "AND landed_per_gb IS NOT NULL AND verdict='yes' "
            "AND COALESCE(page_ok, 1) != 0 AND COALESCE(snipe, 0) = 0 "
            "ORDER BY landed_per_gb ASC", (cut,)).fetchall()

    def snipe_rows(self, hours: float = 72.0) -> list[sqlite3.Row]:
        """Pure auctions inside the snipe window: blessed and live, but never
        on the street - a bid that will close higher must not print as today's
        cheapest. The export turns these into the wall's snipe lane."""
        cut = time.time() - hours * 3600
        return self.db.execute(
            "SELECT * FROM listings WHERE snipe=1 AND matched=1 AND verdict='yes' "
            "AND last_seen>? ORDER BY landed_per_gb ASC", (cut,)).fetchall()

    def record_sightings(self) -> int:
        """Snapshot every verified, live listing into today's sightings.
        Idempotent per day (latest sweep of the day wins)."""
        day = time.strftime("%Y-%m-%d")
        cur = self.db.execute("""
          INSERT OR REPLACE INTO sightings
          SELECT ?, key, make, model, units, vram_unit, vram, fp4, usd,
                 landed_usd, landed_per_gb, ship, source, country, condition,
                 needs
          FROM listings WHERE verdict='yes' AND matched=1 AND last_seen>?""",
                              (day, time.time() - 26 * 3600))
        self.db.commit()
        return cur.rowcount

    def set_page(self, key: str, ok: bool, note: str,
                 usd: float | None = None) -> None:
        """Record an item-page check. A price for the option the title names
        replaces the search card's (usually the cheapest SKU's) price."""
        r = self.db.execute("SELECT price, usd, vram, ship, catalog_id, title, "
                            "units FROM listings WHERE key=?", (key,)).fetchone()
        if r is None:
            return
        if usd and r["vram"]:
            land = landed(usd, r["ship"])
            self.db.execute(
                "UPDATE listings SET usd=?, landed_usd=?, usd_per_gb=?, "
                "landed_per_gb=?, page_usd=?, page_src_price=? WHERE key=?",
                (usd, land, round(usd / r["vram"], 2), round(land / r["vram"], 2),
                 usd, r["price"], key))
            # the page can name a price the floor would never have let in: the
            # search card advertises $3,000 and the option the title names is
            # $28. The old verdict was made against the card's price, so the
            # floor has to be re-applied here or it reaches the board unchecked
            entry = None
            for e in load_catalog():
                if e["id"] == r["catalog_id"]:
                    entry = e
                    break
            fl = eff_floor(entry, r["title"])
            if fl and usd / max(r["units"] or 1, 1) < fl:
                self.db.execute("UPDATE listings SET verdict='no', needs=? "
                                "WHERE key=?", ("page price under floor", key))
        self.db.execute("UPDATE listings SET page_ts=?, page_ok=?, page_note=? "
                        "WHERE key=?", (time.time(), int(ok), note[:200], key))
        self.db.commit()

    def pending_count(self) -> int:
        """Unjudged matched rows in the live window: the gate's queue."""
        return self.db.execute(
            "SELECT COUNT(*) FROM listings WHERE matched=1 AND verdict IS NULL "
            "AND last_seen>?", (time.time() - 72 * 3600,)).fetchone()[0]

    def pending_verdicts(self, limit: int = 60) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT key, title, url, source, price, currency, usd, vram "
            "FROM listings WHERE matched=1 AND verdict IS NULL "
            "AND last_seen>? ORDER BY landed_per_gb ASC LIMIT ?",
            (time.time() - 72 * 3600, limit)).fetchall()

    def set_verdict(self, key: str, ok: bool, units: int | None,
                    vram_total: int | None, reason: str, model: str,
                    needs: str = "", make: str = "", hw_model: str = "") -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO verdicts VALUES(?,?,?,?,?,?,?,?)",
            (key, None, int(ok), units, vram_total, reason, model, time.time()))
        fam = self.db.execute(
            "SELECT catalog_id, usd, units, title FROM listings WHERE key=?",
            (key,)).fetchone()
        entry = floor = None
        if fam and fam[0]:
            for e in load_catalog():
                if e["id"] == fam[0]:
                    entry = e
                    break
        if ok and vram_total:
            floor = (entry or {}).get("min_vram", MIN_VRAM)
        if ok and vram_total and vram_total < floor:
            ok = False  # the gate read the title: it is a sub-floor variant
        if ok and entry and fam["usd"]:
            # a title the gate blessed at a price no real one sells for is
            # the classic fake-card listing ($311 "V100 32GB"); floor wins.
            # Variant floors count: a 24GB Turing card filed under the 48GB
            # Quadro 8000/6000 family carries its own lower floor (eff_floor),
            # and reading floor_usd raw here vetoed 150 real cards.
            fl = eff_floor(entry, fam["title"])
            if fl and fam["usd"] / max(units or fam["units"] or 1, 1) < fl:
                ok = False
        if ok and vram_total:
            # the gate read the title properly: trust its VRAM over the regex
            self.db.execute(
                "UPDATE listings SET verdict='yes', vram=?, units=?, needs=?, "
                "make=?, model=?, vram_unit=?, "
                "usd_per_gb=ROUND(usd/?,2), landed_per_gb=ROUND(landed_usd/?,2) "
                "WHERE key=?", (vram_total, units, needs, make or None,
                                hw_model or None,
                                vram_total // (units or 1),
                                vram_total, vram_total, key))
        else:
            self.db.execute("UPDATE listings SET verdict=?, needs=? WHERE key=?",
                            ("yes" if ok else "no", needs, key))
        self.db.commit()

    def news(self, hours: float = 48.0) -> list[sqlite3.Row]:
        """Gate-blessed new arrivals only: every other board table is
        verified-only, and a re-keyed/renamed listing would otherwise
        republish its old price as "new" unjudged."""
        cut = time.time() - hours * 3600
        return self.db.execute(
            "SELECT * FROM listings WHERE matched=1 AND first_seen>? "
            "AND verdict='yes' AND COALESCE(page_ok,1)!=0 "
            "AND COALESCE(snipe,0)=0 "
            "ORDER BY first_seen DESC", (cut,)).fetchall()

    def drops(self, hours: float = 168.0) -> list[sqlite3.Row]:
        cut = time.time() - hours * 3600
        rows = []
        for r in self.db.execute(
                "SELECT * FROM listings WHERE matched=1 "
                "AND last_price_change>? AND prev_usd>0 "
                "AND verdict='yes' AND COALESCE(page_ok,1)!=0 "
                "AND COALESCE(snipe,0)=0", (cut,)):
            pct = (r["usd"] - r["prev_usd"]) / r["prev_usd"] * 100
            if pct <= -5:
                rows.append((r, round(pct, 1)))
        rows.sort(key=lambda x: x[1])
        return rows

    def unknown(self, hours: float = 336.0) -> list[sqlite3.Row]:
        cut = time.time() - hours * 3600
        return self.db.execute(
            "SELECT * FROM listings WHERE matched=0 AND last_seen>? "
            "ORDER BY last_seen DESC LIMIT 50", (cut,)).fetchall()

    def product_trends(self, days: int = 14) -> dict[str, list]:
        """Daily minimum street USD per catalog product, oldest first.

        Reconstructed from each listing's price-event chain: the price in
        effect on a day is the last event at or before it (the chain's
        first prev_usd is the price before the first recorded change), and
        a listing contributes only on days it was alive. A day with no
        live listing is a None gap, never a zero - "no data" and "free"
        are different facts. Gaps close as the sweep accumulates days.
        """
        day = 86400.0
        now = time.time()
        ends = [now - (days - 1 - i) * day for i in range(days)]
        starts = [e - day for e in ends]
        rows = self.db.execute(
            "SELECT key, product, usd, prev_usd, first_seen, last_seen, "
            "COALESCE(units,1) AS per_unit FROM listings "
            "WHERE matched=1 AND product IS NOT NULL "
            "AND last_seen>? AND usd IS NOT NULL "
            # the sparkline draws under VERIFIED headers; a rejected
            # baseboard or server once pinned MI300X's series 40% low, and a
            # whole gaming PC is not a card family's street price either
            "AND verdict='yes' AND COALESCE(page_ok,1)!=0 "
            "AND COALESCE(whole,0)=0 AND COALESCE(snipe,0)=0",
            (starts[0] - day,)).fetchall()
        if not rows:
            return {}
        events: dict[str, list[tuple]] = {}
        for r in self.db.execute(
                "SELECT key, ts, usd, prev_usd FROM price_events "
                "WHERE key IN (%s) ORDER BY ts"
                % ",".join("?" * len(rows)), [r["key"] for r in rows]):
            events.setdefault(r["key"], []).append(
                (r["ts"], r["usd"], r["prev_usd"]))
        out: dict[str, list] = {}
        for r in rows:
            chain = events.get(r["key"]) or []
            # a lot is priced as a lot: an "8x Gaudi 2" server once drew the
            # family's series at $100,000, which is not what one card costs
            lot = max(r["per_unit"] or 1, 1)
            for i, d_end in enumerate(ends):
                if r["first_seen"] > d_end or r["last_seen"] < starts[i] - day:
                    continue
                price = r["usd"] / lot
                seen_event = False
                for ts, usd, prev in chain:
                    if ts <= d_end:
                        price = usd / lot
                        seen_event = True
                    else:
                        break
                if not seen_event and chain and chain[0][2]:
                    # before its first recorded change the listing sat at
                    # that change's prev price, not at today's price
                    price = chain[0][2] / lot
                if price is None:
                    continue
                series = out.setdefault(r["product"], [None] * days)
                if series[i] is None or price < series[i]:
                    series[i] = round(price, 2)
        return out

    def family_stats(self, hours: float = 72.0) -> dict[str, dict]:
        """Per-family price distribution over ALL verified live listings.

        The board's street line is the cheapest verified listing, and one
        outlier (mispriced lot, mislabel, luck) sets it - Waleed 2027-01-01:
        "get me realistic median prices from all of the verified listings".
        Per-card landed USD (a 4-card lot divides by its units), whole rigs
        excluded, auction snipes excluded, pagecheck-failed excluded. Returns
        median plus the p25/p75 nearest-rank quartiles and the count behind
        each number."""
        cut = time.time() - hours * 3600
        rows = self.db.execute(
            "SELECT product, landed_usd, COALESCE(units,1) AS units FROM listings "
            "WHERE matched=1 AND verdict='yes' AND last_seen>? "
            "AND landed_usd IS NOT NULL AND COALESCE(whole,0)=0 "
            "AND COALESCE(page_ok,1)!=0 AND COALESCE(snipe,0)=0 "
            "AND product IS NOT NULL", (cut,)).fetchall()
        per: dict[str, list] = {}
        for r in rows:
            u = max(r["units"] or 1, 1)
            per.setdefault(r["product"], []).append(r["landed_usd"] / u)
        out: dict[str, dict] = {}
        for p, vals in per.items():
            v = sorted(vals)
            n = len(v)
            def rank(q: float) -> float:
                i = max(0, min(n - 1, int(round(q * (n - 1)))))
                return v[i]
            med = v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2
            out[p] = {
                "med": round(med, 2), "p25": round(rank(0.25), 2),
                "p75": round(rank(0.75), 2), "n": n,
            }
        return out

    def product_trends_monthly(self, months: int = 12) -> dict[str, list]:
        """Monthly minimum street USD per catalog product, oldest first.

        Same price-event reconstruction as product_trends, bucketed by
        calendar month over the last `months` months. A month's value is the
        lower of the price in effect at its middle and at its end - the
        two cheapest points a month can honestly offer without walking
        every day. Waleed's ask 2027-01-01: trends monthly, retention
        forever (nothing here deletes; the DB keeps every listing and
        price event for as long as the sweep runs).
        """
        import calendar
        # month ends: last instant of each of the last `months` calendar months
        ends = []
        t = time.localtime(time.time())
        y, m = t.tm_year, t.tm_mon
        for _ in range(months):
            last = calendar.monthrange(y, m)[1]
            ends.append(time.mktime((y, m, last, 23, 59, 59, 0, 0, -1)))
            m -= 1
            if m == 0:
                m, y = 12, y - 1
        ends.reverse()  # oldest first
        starts = []
        for e in ends:
            lt = time.localtime(e)
            starts.append(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
        rows = self.db.execute(
            "SELECT key, product, usd, prev_usd, first_seen, last_seen, "
            "COALESCE(units,1) AS per_unit FROM listings "
            "WHERE matched=1 AND product IS NOT NULL "
            "AND last_seen>? AND usd IS NOT NULL "
            "AND verdict='yes' AND COALESCE(page_ok,1)!=0 "
            "AND COALESCE(whole,0)=0 AND COALESCE(snipe,0)=0",
            (starts[0] - 86400.0,)).fetchall()
        if not rows:
            return {}
        events: dict[str, list[tuple]] = {}
        for r in self.db.execute(
                "SELECT key, ts, usd, prev_usd FROM price_events "
                "WHERE key IN (%s) ORDER BY ts"
                % ",".join("?" * len(rows)), [r["key"] for r in rows]):
            events.setdefault(r["key"], []).append(
                (r["ts"], r["usd"], r["prev_usd"]))
        out: dict[str, list] = {}
        n = len(ends)
        for r in rows:
            chain = events.get(r["key"]) or []
            lot = max(r["per_unit"] or 1, 1)
            for i, d_end in enumerate(ends):
                if r["first_seen"] > d_end or r["last_seen"] < starts[i]:
                    continue
                d_mid = (starts[i] + d_end) / 2
                best = None
                for probe in (d_mid, d_end):
                    price = r["usd"] / lot
                    seen_event = False
                    for ts, usd, pv in chain:
                        if ts <= probe:
                            price = usd / lot
                            seen_event = True
                        else:
                            break
                    if not seen_event and chain and chain[0][2]:
                        price = chain[0][2] / lot
                    if price is None:
                        continue
                    if best is None or price < best:
                        best = price
                if best is None:
                    continue
                series = out.setdefault(r["product"], [None] * n)
                if series[i] is None or best < series[i]:
                    series[i] = round(best, 2)
        return out


# ---- FX ----

def current_rates(db, max_age_h: float = 30.0) -> dict | None:
    day = time.strftime("%Y-%m-%d")
    row = db.execute("SELECT rates,ts FROM fx WHERE base='USD' AND day=?",
                     (day,)).fetchone()
    if row and time.time() - row["ts"] < max_age_h * 3600:
        return json.loads(row["rates"])
    return None


def refresh_fx(db, fetcher) -> dict | None:
    """Rates as <cur> per 1 USD. Two free sources; whichever answers wins."""
    day = time.strftime("%Y-%m-%d")
    if current_rates(db):
        return current_rates(db)
    urls = (
        "https://open.er-api.com/v6/latest/USD",
        "https://api.frankfurter.dev/v1/latest?base=USD",
    )
    for url in urls:
        try:
            data = json.loads(fetcher(url))
            rates = {"USD": 1.0, **data.get("rates", {})}
            if len(rates) < 10:
                continue
            db.execute(
                "INSERT OR REPLACE INTO fx(day,base,rates,ts) VALUES(?,?,?,?)",
                (day, "USD", json.dumps(rates), time.time()))
            db.commit()
            return rates
        except Exception:
            continue
    # a stale day is better than none
    row = db.execute(
        "SELECT rates FROM fx WHERE base='USD' ORDER BY day DESC LIMIT 1").fetchone()
    return json.loads(row["rates"]) if row else None
