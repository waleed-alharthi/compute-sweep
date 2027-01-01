"""fp4sweep: crawl the markets for >=24GB accelerators, score by landed $/VRAM GB in Oman.

usage:
  python3 -m fp4sweep.run crawl [--only ADAPTER[,ADAPTER]]
  python3 -m fp4sweep.run export
  python3 -m fp4sweep.run status
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time

import yaml

from . import adapters
from .config import AUCTION_SNIPE_H, EXPORT_PATH, SNIPE_DISC_PCT
from . import pagecheck, verify
from .fetch import FetchError, _direct, close_stealth
from .store import Store, connect, load_catalog, refresh_fx

# Removed 2026-10: discovery (generic web pages - articles and store fronts
# ranked as listings), dubizzle (SERP snippets, no page behind them),
# craigslist + kijiji (local pickup only: nothing there can reach Oman).
ADAPTERS = {
    "opensooq": adapters.opensooq,
    "ebay": adapters.ebay,
    "aliexpress_scrape": adapters.aliexpress_scrape,
    "aliexpress": adapters.aliexpress,
    "dhgate": adapters.dhgate,
    "alibaba": adapters.alibaba,
    "yahoojp": adapters.yahoojp,
    "kleinanzeigen": adapters.kleinanzeigen,
    "indiamart": adapters.indiamart,
    "marktplaats": adapters.marktplaats,
    "olx": adapters.olx,
    "amazon": adapters.amazon,
    "retail": adapters.retail,
}

def _delta7(series: list) -> float | None:
    """% change across the last 7 daily points, oldest non-null vs newest."""
    recent = [v for v in series[-7:] if v is not None]
    if len(recent) < 2:
        return None
    old, new = recent[0], recent[-1]
    if not old:
        return None
    return round((new - old) / old * 100, 1)


def _diverse(rows, n: int, per_key: int = 2) -> list:
    """The cheapest n listings, but at most per_key per (product, source):
    ten identical V100 offers from one marketplace say less than the cheapest
    two from each place that has them."""
    out, seen, dupes = [], {}, set()
    for r in rows:
        if r["verdict"] != "yes":
            continue
        # one seller relisting the same offer under several ids (seven
        # AliExpress DGX Sparks at $3,127.75) is one row, not seven
        d = (r["source"], r["product"], round(r["landed_usd"] or 0))
        if d in dupes:
            continue
        dupes.add(d)
        k = (r["product"], r["source"])
        if seen.get(k, 0) >= per_key:
            continue
        seen[k] = seen.get(k, 0) + 1
        out.append(r)
        if len(out) >= n:
            break
    return out


def _cards(active) -> list:
    """Rows that price the part itself. A complete gaming PC filed under the GPU
    inside it is not what that card costs, so it never leads BEST, a family's
    minimum or the trend series (Waleed's call, 2026-12-01). The machines are
    not hidden: _servers takes them."""
    return [r for r in active if not r["whole"]]


def _servers(active) -> list:
    """Complete machines and lots: whole servers a buyer plugs in once, ranked
    by the same landed $/GB as everything else. Rows the matcher read as a
    machine (whole) belong here rather than in a card family's price."""
    return _diverse([r for r in active if r["whole"]
                     or (r["units"] or 1) >= 2
                     and "server" in (r["title"] or "").lower()
                     + (r["model"] or "").lower()
                     or (r["units"] or 1) >= 4], 12)


def _dedup(rows, seen=None):
    """Same-seller duplicate listings are not extra supply: identical
    normalized title + price from one source collapses to the first row
    (active is cheapest-landed-first, so the first is the cheapest).
    Waleed's ask 2027-01-01: remove duplicates automatically. Cross-source
    identical titles stay separate - alibaba copy-paste culture makes those
    genuinely different sellers."""
    out, seen = [], seen if seen is not None else set()
    for r in rows:
        key = (r["source"], re.sub(r"\W+", "", (r["title"] or "").lower())[:80],
               round(r["usd"] or 0.0, 2))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def _street_rows(active) -> list:
    """Each family's representative row: its cheapest SINGLE card, falling back
    to a lot only when no single unit is live. A 25-card lot's $25,845 is not
    what one W6800 costs, and a $2,300 gaming PC is not what an RTX 5090 costs.
    A card family whose live verified rows are all complete machines gets no
    street row: "no verified card price" is the honest answer."""
    single, any_ = {}, {}
    for r in _cards(active):
        any_.setdefault(r["product"], r)
        if (r["units"] or 1) == 1:
            # cheapest SINGLE CARD in dollars: active is ordered by landed
            # $/GB, which picks a dearer bigger card over a cheaper
            # smaller-capacity one when capacities differ inside a family
            cur = single.get(r["product"])
            if cur is None or (r["landed_usd"] or 0.0) < (cur["landed_usd"] or 0.0):
                single[r["product"]] = r
    return [single.get(p) or any_[p] for p in any_]


def board(active) -> list:
    """Every row the walls would show: BEST, SERVERS and each family's
    cheapest (the STREET row). The item-page check walks exactly this.
    COMPLETE MACHINES count for SERVERS only: they must not win BEST."""
    rows, seen = [], set()
    for r in _diverse(_cards(active), 40) + _servers(active) + _street_rows(active):
        if r["key"] not in seen:
            seen.add(r["key"])
            rows.append(r)
    return rows


def _fit(gb: int) -> str:
    """Can one unit run the ~94GB int4 model + KV? From the master sheet."""
    units = -(-105 // gb) if gb else 99
    return "1u" if units <= 1 else f"x{units}"


def crawl(db, only: str | None):
    catalog = load_catalog()
    store = Store(db)
    refresh_fx(db, _direct)
    names = only.split(",") if only else list(ADAPTERS)
    counts: dict[str, int] = {}
    for name in names:
        fn = ADAPTERS.get(name)
        if not fn:
            print(f"unknown adapter {name}", file=sys.stderr)
            continue
        n = 0
        try:
            for cand in fn():
                try:
                    store.upsert(cand, catalog)
                    n += 1
                except Exception as exc:  # one bad candidate must not stop a run
                    print(f"[{name}] store error: {exc}", file=sys.stderr)
        except Exception as exc:
            print(f"[{name}] aborted: {exc}", file=sys.stderr)
        counts[name] = n
        print(f"[{name}] {n} candidates")
    return counts


def export(db):
    store = Store(db)
    now = time.time()
    active = store.active()
    news = store.news(48)
    drops = store.drops(168)
    unknown = store.unknown()
    catalog = {e["id"]: e for e in load_catalog()}
    trends = store.product_trends(14)
    trends_m = store.product_trends_monthly(12)
    fstats = store.family_stats()

    def _row(r, now=None) -> dict:
        now = now or time.time()
        t = trends.get(r["product"]) or []
        row = {
            "src": r["source"], "title": r["title"][:90], "url": r["url"],
            "usd": r["usd"], "price": r["price"], "cur": r["currency"],
            "gb": r["vram"], "product": r["product"], "fp4": r["fp4"],
            "per_gb": r["landed_per_gb"], "list_per_gb": r["usd_per_gb"],
            "landed": r["landed_usd"], "ship": r["ship"],
            "units": r["units"], "verdict": r["verdict"],
            "needs": r["needs"] or "",
            "make": r["make"] or "", "model": r["model"] or "",
            "vram_unit": r["vram_unit"],
            "cond": r["condition"],
            "country": r["country"], "region": r["region"],
            "age_h": round((now - (r["first_seen"] or now)) / 3600, 1),
            "chg_h": round((now - (r["last_price_change"] or now)) / 3600, 1),
            "bw": catalog.get(r["catalog_id"] or "", {}).get("bw"),
            "t7": t[-7:], "d7": _delta7(t),
        }
        return row

    street = []
    for r in _street_rows(active):
        p = r["product"]
        gb = r["vram"] or 0
        t = trends.get(p) or []
        street.append({
            "product": p, "gb": gb,
            "bw": catalog.get(r["catalog_id"] or "", {}).get("bw"),
            "fp4": r["fp4"], "fit": _fit(gb),
            "min_usd": r["landed_usd"], "per_gb": r["landed_per_gb"],
            "n": sum(1 for a in _cards(active) if a["product"] == p),
            "t7": t[-7:], "d7": _delta7(t),
            "tm": trends_m.get(p, []),
            "med": (fstats.get(p) or {}).get("med"),
            "p25": (fstats.get(p) or {}).get("p25"),
            "p75": (fstats.get(p) or {}).get("p75"),
            "medn": (fstats.get(p) or {}).get("n"),
        })
    street.sort(key=lambda s: s["per_gb"] or 9e9)

    # snipe lane: pure auctions closing inside the window, priced against the
    # family's verified street so the discount is the same number the board
    # uses everywhere else
    street_pg = {s["product"]: s["per_gb"] for s in street if s["per_gb"]}
    snipes = []
    for r in store.snipe_rows():
        end = (json.loads(r["raw"] or "{}") or {}).get("end")
        if not end:
            continue
        left = end - now
        if left <= 0 or left > AUCTION_SNIPE_H * 3600:
            continue
        mkt = street_pg.get(r["product"])
        if not mkt or not r["landed_per_gb"]:
            continue  # no verified market to be below
        if r["landed_per_gb"] > (100 - SNIPE_DISC_PCT) / 100 * mkt:
            continue  # at or above the street: not a snipe, just a listing
        snipes.append({
            "product": r["product"], "title": r["title"][:90], "url": r["url"],
            "gb": r["vram"], "src": r["source"], "cond": r["condition"],
            "usd": r["usd"], "landed_usd": r["landed_usd"],
            "per_gb": r["landed_per_gb"], "market_per_gb": mkt,
            "disc_pct": (round(100 - 100 * r["landed_per_gb"] / mkt, 1)
                         if mkt and r["landed_per_gb"] else None),
            "left_h": round(left / 3600, 1),
        })
    snipes.sort(key=lambda s: s["left_h"])

    # Per-family drill-in (Waleed's ask, 2027-01-01): the verified live
    # listings behind each family, split into single cards and whole rigs so
    # the wall app can show "what options does this family have" and tag
    # families cards/rigs/both. `active` is cheapest-landed-first, so the
    # capped slices are the cheapest options without a second sort.
    fam: dict[str, dict] = {}
    fam_seen: dict[str, set] = {}
    lst: dict[str, list] = {}
    for r in active:
        p = r["product"]
        if not p:
            continue
        d = fam.setdefault(p, {"cards": 0, "rigs": 0, "c": [], "r": []})
        dset = fam_seen.setdefault(p, set())
        row = {
            "t": r["title"][:90], "u": r["url"], "s": r["source"],
            "p": r["usd"], "l": r["landed_usd"], "v": r["vram"],
            "n": r["units"], "age": round((now - (r["last_seen"] or now)) / 3600, 1),
            "c": r["condition"], "cc": r["country"],
        }
        dkey = (r["source"], re.sub(r"\W+", "", (r["title"] or "").lower())[:80],
                round(r["usd"] or 0.0, 2))
        dup = dkey in dset
        if r["whole"]:
            d["rigs"] += 1
        else:
            d["cards"] += 1
        # the wall's source filter (Waleed 2027-01-01) needs every verified
        # live listing, not a capped slice: min/median/counts/tag chips and
        # the drill-in all recompute client-side over the enabled sources
        if not dup:
            dset.add(dkey)
            lst.setdefault(p, []).append(dict(row, w=bool(r["whole"])))
        # cheapest brand-new verified listing per family (Waleed 2027-01-01:
        # "listed also include the prices for brand new items where they are
        # available to purchase"): condition-flagged new, not blank/used
        cond = (r["condition"] or "").lower()
        if not r["whole"] and ("new" in cond) and ("renew" not in cond):
            per = (r["landed_usd"] or r["usd"] or 0.0) / max(r["units"] or 1, 1)
            cur = d.get("newp")
            if per > 0 and (cur is None or per < cur["_per"]):
                d["newp"] = dict(row, w=False, _per=per, c="new")
    for p, rows in lst.items():
        rows.sort(key=lambda x: (x["l"] or x["p"] or 1e18) / max(x["n"] or 1, 1))

    # brand-new-item sources + quote contacts per family (new_sources.yaml;
    # every url curl-verified 2027-01-01 unless its note says bot-walled)
    nsrc = {}
    nsrc_path = os.path.join(os.path.dirname(__file__), "new_sources.yaml")
    if os.path.exists(nsrc_path):
        nsrc = yaml.safe_load(open(nsrc_path).read()) or {}
    for fp_, d in fam.items():
        if d.get("newp"):
            d["newp"].pop("_per", None)
        e = nsrc.get(fp_) or {}
        d["nw"] = e.get("new") or []
        d["qt"] = e.get("quotes") or []

    payload = {
        "generated": now,
        "stats": {
            "active": len(active),
            "new_48h": len(news),
            "drops_7d": len(drops),
            "unknown": len(unknown),
            # gate queue depth: a gate that dies silently (Nov 21-30 outage)
            # shows up here as a number that only grows
            "unjudged": store.pending_count(),
            # the wall shows the count even at zero: an empty lane with the
            # key present reads "nothing closing under market"
            "snipes": len(snipes),
        },
        "news": [_row(r, now) for r in news[:20]],
        "drops": [dict(_row(r, now), drop_pct=pct) for r, pct in drops[:10]],
        "best": [_row(r, now) for r in _diverse(_dedup(_cards(active)), 40)],
        "servers": [_row(r, now) for r in _dedup(_servers(active))],
        "street": street,
        "fam": fam,
        "lst": lst,
        "snipes": snipes[:12],
        "unknown": [{"title": r["title"][:80], "src": r["source"],
                     "usd": r["usd"], "url": r["url"]} for r in unknown[:20]],
    }
    EXPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = EXPORT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(EXPORT_PATH)
    return payload


def status(db):
    tot = db.execute("SELECT COUNT(*) c, SUM(matched) m FROM listings").fetchone()
    last = db.execute("SELECT MAX(last_seen) t FROM listings").fetchone()["t"]
    print(f"listings: {tot['c']} total, {tot['m'] or 0} matched")
    print(f"last sighting: {time.strftime('%F %T', time.localtime(last)) if last else 'never'}")
    print(f"export: {EXPORT_PATH}")


def _pagecheck(db, budget: int = 60) -> None:
    from .fetch import stealth_page
    try:
        ok, bad = pagecheck.run(Store(db), board, stealth_page, budget=budget)
    finally:
        close_stealth()
    print(f"[pagecheck] {ok} pages ok, {bad} dropped", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fp4sweep")
    ap.add_argument("cmd", choices=["crawl", "export", "status", "verify", "rematch",
                                       "pagecheck", "mark"])
    ap.add_argument("--only")
    # how far back to re-read the stored titles: rematch's 72h is the board's
    # own window, while `mark` restamps listings.whole across the trend series
    ap.add_argument("--hours", type=float)
    args = ap.parse_args(argv)
    # a manual writer across the :59 timer mark once killed the hour's whole
    # crawl on SQLITE_LOCKED (schema DDL does not honour the busy timeout);
    # an hour of board staleness is not worth a minute of retrying
    for attempt in range(10):
        try:
            db = connect()
            break
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == 9:
                raise
            print(f"[db] locked by another writer, retry {attempt + 1}/10",
                  flush=True)
            time.sleep(30)
    if args.cmd == "crawl":
        try:
            crawl(db, args.only)
        finally:
            close_stealth()
        ok, bad = verify.run(Store(db))
        print(f"[verify] {ok} real, {bad} rejected")
        _pagecheck(db)
        print(f"[sightings] {Store(db).record_sightings()} rows for today")
        export(db)
    elif args.cmd == "verify":
        ok, bad = verify.run(Store(db), max_batches=120)
        print(f"[verify] {ok} real, {bad} rejected")
        export(db)
    elif args.cmd == "mark":
        # listings.whole only: no verdicts touched, no LLM cost
        n = Store(db).mark_machines(load_catalog(), args.hours or 24 * 45)
        print(f"[mark] {n} rows restamped as machine or card")
        export(db)
    elif args.cmd == "rematch":
        # after a catalog edit: re-file live rows now, gate the moved ones
        print(f"[rematch] {Store(db).rematch(load_catalog(), args.hours or 72)}")
        ok, bad = verify.run(Store(db), max_batches=120)
        print(f"[verify] {ok} real, {bad} rejected")
        export(db)
    elif args.cmd == "pagecheck":
        _pagecheck(db, budget=150)
        export(db)
    elif args.cmd == "export":
        export(db)
    else:
        status(db)


if __name__ == "__main__":
    main()
