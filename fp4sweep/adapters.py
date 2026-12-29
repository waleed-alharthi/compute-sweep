"""Source adapters. Each is a generator of Candidates; run.py drives them.

Politeness is deliberate: page budgets and sleeps keep one hour of crawling
per site to a few dozen requests, which is also what keeps the crawl alive.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import time
from urllib.parse import urlencode

from .config import SEARXNG
from .extract import extract_page
from .fetch import FetchError, _browserless, get
from .model import Candidate, parse_price

# ---------------------------------------------------------------- OpenSooq

# Oman only, by Waleed's decision 2026-10-17: the other OpenSooq countries
# are contact-by-phone classifieds and delivery there cannot be guaranteed.
OPENSOOQ_COUNTRIES = ("om",)
OPENSOOQ_CATS = (
    # verified 2026-10-17: these carry live Oman ads. The old trio
    # (laptops-netbooks, desktop-pcs, tvs-and-satellites) returned zero
    # items - OpenSooq Oman renamed them. Language is display chrome: the
    # Arabic slugs surface the identical ad IDs, so English-only is fine.
    "computers-and-laptops/graphic-cards",
    "computers-and-laptops/computer-parts-and-components",
    "computers-and-laptops/gaming-pc",
    "computers-and-laptops/computers",
    "computers-and-laptops/servers",
    "computers-and-laptops/laptops",
)
CONDITION_RE = re.compile(r"\b(new|sealed|used|مستعمل|جديد)\b", re.I)


def _next_data(page: str):
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>',
                  page, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def _walk_products(obj):
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, dict):
            t = cur.get("@type")
            if (t == "Product" or ("url" in cur and "price" in cur and "name" in cur)):
                yield cur
            stack.extend(cur.values())
        elif isinstance(cur, str) and cur.lstrip().startswith("{") and '"@type"' in cur:
            try:
                stack.append(json.loads(cur))  # double-encoded state blobs
            except json.JSONDecodeError:
                pass


def opensooq(pages: int = 6, sleep: float = 1.2):
    # 6 pages x ~30 covers the full Oman inventory in each productive
    # category (graphic-cards holds ~94 ads, the rest ~120); deeper pages
    # come back empty and the loop breaks on the first empty one.
    for country in OPENSOOQ_COUNTRIES:
        for cat in OPENSOOQ_CATS:
            for page_no in range(1, pages + 1):
                url = (f"https://{country}.opensooq.com/en/{cat}"
                       + (f"?page={page_no}" if page_no > 1 else ""))
                try:
                    body, rung = get(url)
                except FetchError:
                    break
                state = _next_data(body)
                found = 0
                if state is not None:
                    for item in _walk_products(state):
                        price, cur = None, None
                        offers = item.get("offers")
                        offers = offers[0] if isinstance(offers, list) and offers else offers
                        if isinstance(offers, dict) and offers.get("price"):
                            price, cur = offers["price"], offers.get("priceCurrency")
                        elif item.get("price") not in (None, ""):
                            price, cur = item["price"], item.get("priceCurrency")
                        if price in (None, "") or not item.get("url"):
                            continue
                        desc = str(item.get("description") or "")
                        title = str(item.get("name") or "")
                        cond = CONDITION_RE.search(title + " " + desc[:120])
                        yield Candidate(
                            source="opensooq",
                            ext_id=str(item.get("sku") or
                                       re.search(r"\d+", item["url"]).group(0)
                                       if re.search(r"\d+", item["url"]) else price),
                            url=item["url"], title=title,
                            price=float(price),
                            currency=(cur or "USD").upper(),
                            region=str(item.get("region") or ""), country=country,
                            condition=("used" if cond and cond.group(1).lower()
                                       in ("used", "مستعمل") else
                                       "new" if cond else ""),
                            evidence=rung, meta={"cat": cat})
                        found += 1
                if not found:  # state route failed: fall back to page extraction
                    yield from extract_page(body, url, source="opensooq",
                                            evidence=rung, country=country)
                time.sleep(sleep)

# ---------------------------------------------------------------- eBay

EBAY_TERMS = ("rtx 5090", "rtx pro 6000 blackwell", "rtx pro 5000 blackwell",
              "dgx spark", "tenstorrent", "jetson agx thor", "mac studio m5 max 128",
              "rtx 4090", "rtx 3090", "rtx a6000 48gb",
              # API route made these reachable; the HTML ladder could never
              "tesla v100 32gb", "tesla v100s 32gb", "tesla p40 24gb",
              "tesla m40 24gb", "a100 80gb", "a40 48gb", "a30 24gb",
              "rtx 6000 ada 48gb", "quadro rtx 8000 48gb",
              "quadro rtx 6000 24gb", "titan rtx 24gb",
              "rtx 4500 ada", "rtx a4500 20gb", "rtx 4000 sff ada",
              "2080 ti 22gb", "rtx 3090 48gb", "tesla a16 64gb",
              "gaudi 3 128gb", "intel gaudi 2 hl-225h", "mi325x",
              "mi50 32gb", "mi60 32gb", "mi100 32gb", "mi210 64gb",
              "mi300x", "radeon pro w7900", "7900 xtx",
              "atlas 300i duo", "nvidia l4 24gb", "l40s 48gb",
              "rtx 5000 ada", "arc pro b60", "tenstorrent blackhole p150",
              "ai max 395 128gb", "agx orin 64gb",
              "rtx a5000 24gb", "rtx pro 4000 blackwell", "rtx pro 4500 blackwell",
              "v100 sxm2", "gpu server 4", "8 way gpu server",
              # added 2026-10-31: shipping 32-96GB parts the sweep never searched
              "radeon ai pro r9700", "radeon ai pro r9600d", "arc pro b70",
              "radeon pro w7800", "radeon pro w6800 32gb", "rtx 5090 96gb",
              "rtx 4080 super 32gb", "nvidia l20 48gb", "mac studio m5 ultra",
              "jetson t4000", "tenstorrent quietbox",
              # added 2026-11-05
              "rtx pro 5500 blackwell", "rtx spark", "dgx spark 64gb",
              "ryzen ai max+ pro 495", "mac mini m5 pro 64gb", "mac mini 64gb",
              "huawei atlas 350",
              # added 2026-12-01 (360 sweep: new families + real 20GB mod market)
              "rtx 3080 20gb", "arc pro b50", "mi350p 144gb")


def _ebay_api(sleep: float = 1.0):
    """Browse API route: same terms, JSON instead of scraped HTML."""
    from . import ebay_api
    for term in EBAY_TERMS:
        n = 0
        try:
            for it in ebay_api.search(term):
                n += 1
                price = (it.get("price") or {}).get("value")
                cur = (it.get("price") or {}).get("currency")
                if price is None or not cur:
                    continue
                cond = (it.get("conditionDescription") or "").lower()
                # current Browse API returns itemId as "v1|<legacy>|0" and no
                # human link; the old numeric part is what ebay.com/itm wants
                raw_id = str(it.get("itemId", ""))
                legacy = raw_id.split("|")[1] if "|" in raw_id else raw_id
                link = (it.get("link") or {}).get("href") or \
                    "https://www.ebay.com/itm/" + legacy
                # ext_id is the NUMERIC id so the HTML ladder (auctions) and
                # this route upsert the same key: Browse API format is
                # "v1|<id>|0" and would otherwise duplicate every item
                yield Candidate(source="ebay", ext_id=legacy,
                                url=link,
                                title=html.unescape(it.get("title") or ""),
                                price=float(price), currency=cur,
                                country=(it.get("itemLocation") or {})
                                .get("country", "US").lower(),
                                condition="used" if "used" in cond or "pre-owned" in cond else
                                ("new" if "new" in cond else ""),
                                evidence="ebay-browse-api",
                                meta={"term": term,
                                      "shipping": (it.get("shippingOptions") or [{}])[0]
                                      .get("importTax", "")})
        except Exception as e:
            print(f"  [ebay api] {term!r}: {str(e)[:120]}", flush=True)
            raise
        time.sleep(sleep)


def ebay(sleep: float = 6.0):
    from . import ebay_api
    if ebay_api.available():
        try:
            yield from _ebay_api()
        except Exception as e:
            print(f"  [ebay] Browse API failed ({str(e)[:100]}), ladder takes over",
                  flush=True)
    # The Browse API only answers fixed-price + best-offer: auctions exist
    # nowhere in it. The HTML search pages do carry them, so this pass is the
    # only way auctions reach the board. But eBay geo-walls HTML search from
    # Oman (re-confirmed 2026-12-01 cold + warmed profiles: identical
    # 1,739-byte shell on every rung), so running all ~70 terms through the
    # wall adds 8+ minutes and ZERO rows to every crawl - and the crawl dies
    # at TimeoutStartSec=50min, which would skip verify AND export.
    # Probe one term per crawl; the full auction pass resumes the moment
    # the wall lifts (egress change, or eBay relaxing Oman).
    def _ladder(term: str) -> list:
        url = ("https://www.ebay.com/sch/i.html?" + urlencode(
            {"_nkw": term, "_sop": 15, "LH_PrefLoc": ""}) + "&_ipg=60")
        try:
            body, rung = get(url)
        except FetchError:
            return []
        out = []
        pairs = re.findall(
            r'href="(https://www\.ebay\.com/itm/\d+)[^"]*"[^>]*>.{0,600}?'
            r'<span[^>]*(?:s-item__title|s-link__title)[^>]*>(?:<span[^>]*>[^<]*</span>)?'
            r'([^<]{8,150})</span>.{0,600}?s-item__price[^>]*>(?:<span[^>]*>)?([^<]+)',
            body, re.S)
        seen = set()
        for item_url, title, price_text in pairs:
            if item_url in seen:
                continue
            seen.add(item_url)
            pp = parse_price(price_text, "USD")
            if not pp:
                continue
            clean = re.sub(r"<[^>]+>", "", title)
            out.append(Candidate(source="ebay",
                                 ext_id=item_url.rsplit("/", 1)[-1],
                                 url=item_url, title=clean, price=pp[0],
                                 currency=pp[1], country="us",
                                 condition="used" if re.search(r"used|pre-?own", clean, re.I) else "",
                                 evidence=rung, meta={"term": term}))
        return out

    got = _ladder(EBAY_TERMS[0])
    yield from got
    if not got:
        print("  [ebay] search page walled: auction pass skipped", flush=True)
        return
    time.sleep(sleep)
    for term in EBAY_TERMS[1:]:
        yield from _ladder(term)
        time.sleep(sleep)

# ---------------------------------------------------------------- AliExpress

AE_TERMS = ("rtx 5090", "rtx pro 6000", "dgx spark", "tenstorrent",
            "jetson agx thor", "ascent gx10", "rtx 5090 gpu",
            "rtx 3080 20gb", "arc pro b50")


def aliexpress(sleep: float = 1.0):
    from . import aliexpress_api
    if not aliexpress_api.available():
        print("  [aliexpress] API disabled: no ~/.config/fp4sweep/aliexpress.json"
              " (aliexpress_scrape covers the site)", flush=True)
        return
    for term in AE_TERMS:
        try:
            for it in aliexpress_api.product_query(term):
                pid = str(it.get("product_id") or it.get("productId") or "")
                amount = it.get("sum_amount") or it.get("sumAmount") or \
                    (it.get("sale_price") or {})
                try:
                    price = float(str(amount).strip())
                except (TypeError, ValueError):
                    continue
                if price < 100:
                    continue
                yield Candidate(
                    source="aliexpress", ext_id=pid,
                    url=f"https://www.aliexpress.com/item/{pid}.html",
                    title=html.unescape(str(it.get("subject") or term)),
                    price=price, currency=it.get("currency") or "USD",
                    country="cn", condition="new",
                    evidence="ae-api", meta={"term": term})
        except Exception as e:
            print(f"  [aliexpress] {term!r}: {str(e)[:120]}", flush=True)
            return
        time.sleep(sleep)


# ------------------------------------------------ scrapers without any API

def _unesc(s: str) -> str:
    """Decode a JSON string body properly: unicode_escape mangles non-ASCII."""
    try:
        return json.loads('"' + s + '"')
    except Exception:
        return s

def kleinanzeigen(sleep: float = 3.0):
    """German classifieds: every card is server-rendered with its own
    ld+json block; price sits next to it in German number format."""
    for term in ("rtx 5090", "rtx pro 6000", "dgx spark", "tenstorrent"):
        url = ("https://www.kleinanzeigen.de/s-ecommerce/pc-zubehoer/k0?"
               + urlencode({"keywords": term}))
        try:
            body, rung = get(url)
        except FetchError:
            continue
        for blk in re.split(r"<article", body)[1:]:
            adid = re.search(r'data-adid="(\d+)"', blk)
            href = re.search(r'data-href="([^"]+)"', blk)
            tm = re.search(r'"title":"((?:[^"\\]|\\.)*)"', blk)
            pm = re.search(r'([\d][\d.,]{1,12})\s*€', blk)
            if not (adid and href and tm and pm):
                continue
            pp = parse_price(pm.group(0), "EUR")
            if not pp or pp[0] < 100:
                continue
            yield Candidate(
                source="kleinanzeigen", ext_id=adid.group(1),
                url="https://www.kleinanzeigen.de" + href.group(1),
                title=_unesc(tm.group(1)),
                price=pp[0], currency=pp[1], country="de",
                evidence=rung, meta={"term": term})
        time.sleep(sleep)


def aliexpress_scrape():
    """Wholesale search pages embed the product list as JSON. Runs even once
    the affiliate API is live: same source+product id, so the store dedupes
    and the later (API) upsert wins the evidence field."""
    page = 1
    for term in AE_TERMS:
        try:
            body, rung = get(
                f"https://www.aliexpress.com/w/wholesale-{term.replace(' ', '-')}.html")
        except FetchError:
            continue
        seen = set()
        for m in re.finditer(r'"productId":"(\d+)"(.{0,4000}?)"formattedPrice":"([^"]+)"',
                             body, re.S):
            pid, blob, fmt = m.group(1), m.group(2), m.group(3)
            if pid in seen:
                continue
            seen.add(pid)
            pp = parse_price(html.unescape(fmt), "USD")
            tm = re.search(r'"displayTitle":"((?:[^"\\]|\\.)*)"', blob)
            if not pp or pp[0] < 100:
                continue
            title = _unesc(tm.group(1)) if tm else term
            yield Candidate(source="aliexpress", ext_id=pid,
                            url=f"https://www.aliexpress.com/item/{pid}.html",
                            title=html.unescape(title),
                            price=pp[0], currency=pp[1], country="cn",
                            condition="new", evidence="scrape-" + rung,
                            meta={"term": term})
        time.sleep(1.5)


def indiamart(sleep: float = 3.0):
    for term in ("rtx 5090", "rtx pro 6000", "dgx spark"):
        url = ("https://dir.indiamart.com/search.mp?"
               + urlencode({"ss": term}))
        try:
            body, rung = get(url)
        except FetchError:
            continue
        for blk in re.split(r'href="/products/\?id=', body)[1:]:
            pid = re.match(r"(\d+)", blk)
            t = re.search(r">([^<]{15,120})</a>", blk[:4000])
            pm = re.search(r"₹(?:<!-- -->\s*)*([\d][\d,]{2,12})", blk[:4000])
            if not (pid and t and pm):
                continue
            pp = parse_price("INR " + pm.group(1).replace(",", ""), "INR")
            if not pp or pp[0] < 20000:
                continue
            yield Candidate(source="indiamart", ext_id=pid.group(1),
                            url="https://dir.indiamart.com/products/?id="
                                + pid.group(1),
                            title=html.unescape(t.group(1)).strip(),
                            price=pp[0], currency="INR", country="in",
                            condition="new", evidence=rung, meta={"term": term})
        time.sleep(sleep)


# ------------------------------------------------- browser/direct custom parses

CL_CITIES = ("sfbay", "newyork", "losangeles", "chicago", "dallas", "seattle",
             "boston", "miami", "atlanta", "washingtondc", "philadelphia",
             "denver", "portland", "austin", "phoenix")


def craigslist(sleep: float = 2.0):
    for term in ("rtx 5090", "rtx pro 6000", "dgx spark", "tenstorrent"):
        for city in CL_CITIES:
            url = (f"https://{city}.craigslist.org/search/sss?"
                   + urlencode({"query": term, "min_price": 100}))
            try:
                body, rung = get(url)
            except FetchError:
                continue
            for m in re.finditer(
                    r'<li class="cl-static-search-result" title="([^"]{8,150})">'
                    r'\s*<a href="([^"]+)".{0,200}?'
                    r'<div class="price">\$([\d,]+)', body, re.S):
                title, href, price = m.groups()
                pp = parse_price("$" + price, "USD")
                if not pp or pp[0] < 100:
                    continue
                yield Candidate(source="craigslist",
                                ext_id=href.rstrip("/").rsplit("/", 1)[-1],
                                url=href, title=html.unescape(title),
                                price=pp[0], currency="USD", country="us",
                                condition="used", evidence=rung,
                                meta={"city": city, "term": term})
            time.sleep(sleep)


def marktplaats(sleep: float = 3.0):
    for term in ("rtx 5090", "rtx pro 6000", "dgx spark"):
        url = "https://www.marktplaats.nl/q/" + term.replace(" ", "-") + "/"
        try:
            body, rung = get(url)
        except FetchError:
            continue
        state = _next_data(body)
        seen = set()

        def walk(node):
            if isinstance(node, dict):
                pi = node.get("priceInfo")
                ttl = node.get("title")
                vid = node.get("vipId") or node.get("itemId")
                if pi and ttl and vid and str(vid) not in seen:
                    cents = (pi or {}).get("priceCents")
                    ptype = (pi or {}).get("priceType", "")
                    if cents and ptype in ("FIXED", "NEGOTIABLE", "SEE_DESCRIPTION") \
                            and ptype != "SEE_DESCRIPTION":
                        seen.add(str(vid))
                        pp = (cents or 0) / 100.0
                        if pp >= 100:
                            yield Candidate(
                                source="marktplaats", ext_id=str(vid),
                                url="https://www.marktplaats.nl/v/"
                                    "a/" + str(vid),
                                title=html.unescape(str(ttl)),
                                price=pp, currency="EUR", country="nl",
                                condition="used", evidence=rung,
                                meta={"term": term})
                for v in node.values():
                    yield from walk(v)
            elif isinstance(node, list):
                for v in node:
                    yield from walk(v)
        if state is not None:
            yield from walk(state)
        time.sleep(sleep)


def kijiji(sleep: float = 2.0):
    """Search pages are bot-walled, but item pages are SSR with ld+json
    Offers - same pattern as haraj: the search index finds the ad urls."""
    import datetime as dt
    today = dt.date.today().isoformat()
    for term in ("kijiji rtx 5090", "kijiji rtx pro 6000", "kijiji dgx spark",
                 "kijiji tenstorrent"):
        for r in _searxng(term):
            url = r.get("url") or ""
            m = re.match(r"https://www\.kijiji\.ca/v-[a-z-]+/[a-z-]+/.+/(\d{9,})",
                         url)
            if not m:
                continue
            try:
                body, rung = get(url)
            except FetchError:
                continue
            off = re.search(r'"@type":\s*"Offer","availability[^"]*"[^"]*",'
                            r'"price":"([\d.]+)","priceCurrency":"CAD"'
                            r'(?:.*?"validThrough":"(\d{4}-\d\d-\d\d)")?',
                            body, re.S)
            nm = re.search(r'"@type":\s*"Product","name":"([^"]+)"', body)
            if not (off and nm):
                continue
            if off.group(2) and off.group(2) < today:
                continue  # the index still serves expired ads
            price = float(off.group(1))
            if price < 100:
                continue
            yield Candidate(source="kijiji", ext_id=m.group(1), url=url,
                            title=html.unescape(nm.group(1)),
                            price=price, currency="CAD", country="ca",
                            condition="used", evidence=rung,
                            meta={"term": term})
        time.sleep(sleep)


def amazon(sleep: float = 5.0):
    """Search results are browser-rung only: direct gets a 200 soft-block page."""
    for term in ("rtx 5090", "rtx pro 6000", "dgx spark", "tenstorrent",
                 "radeon ai pro r9700", "arc pro b70"):
        url = "https://www.amazon.com/s?" + urlencode({"k": term})
        try:
            body = _browserless(url)
        except Exception:
            continue
        seen = set()
        for blk in re.split(r'data-asin="', body)[1:]:
            asin = re.match(r"([A-Z0-9]{10})", blk)
            if not asin or asin.group(1) in seen:
                continue
            # a card is a brand <h2> ("PNY") then a title <h2 aria-label=...>;
            # one regex across both used to run on into "4.6 out of 5 stars"
            parts = []
            for attrs, inner in re.findall(r"<h2([^>]*)>(.*?)</h2>", blk, re.S):
                label = re.search(r'aria-label="([^"]+)"', attrs)
                text = html.unescape(label.group(1) if label
                                     else re.sub(r"<[^>]+>", "", inner)).strip()
                if text and "out of 5 stars" not in text:
                    parts.append(text)
            title = " ".join(parts)[:150]
            p = re.search(r'class="a-offscreen">\$([\d,]+(?:\.\d\d)?)', blk)
            if len(title) < 12 or not p:
                continue
            pp = parse_price("$" + p.group(1), "USD")
            if not pp or pp[0] < 100:
                continue
            seen.add(asin.group(1))
            yield Candidate(source="amazon", ext_id=asin.group(1),
                            url="https://www.amazon.com/dp/" + asin.group(1),
                            title=title,
                            price=pp[0], currency="USD", country="us",
                            condition="new", evidence="browser",
                            meta={"term": term})
        time.sleep(sleep)


def olx(sleep: float = 3.0):
    for domain, country, cur in (("olx.pl", "pl", "PLN"),):
        for term in ("rtx 5090", "rtx pro 6000", "dgx spark"):
            url = f"https://www.{domain}/elektronika/q-" + \
                term.replace(" ", "-") + "/"
            try:
                body, rung = get(url)
            except FetchError:
                continue
            seen = set()
            for m in re.finditer(
                    r'"name":"((?:[^"\\]|\\.){8,160})","price":([\d.]{3,12}),'
                    r'"url":"(https://www\.olx\.pl/d/oferta/[^"]+-ID(\w+)\.html)"',
                    body):
                title, price, adurl, oid = m.groups()
                if oid in seen:
                    continue
                seen.add(oid)
                try:
                    p = float(price)
                except ValueError:
                    continue
                if p < 100:
                    continue
                yield Candidate(source="olx", ext_id=oid,
                                url=adurl,
                                title=json.loads('"' + title + '"'),
                                price=p, currency=cur, country=country,
                                condition="used", evidence=rung,
                                meta={"term": term})
            time.sleep(sleep)


# ---------------------------------------------------------------- SearXNG:
# dubizzle (Imperva-walled, priced URL slugs) + the dark-alley discovery loop

DUBIZZLE_TERMS = ("rtx 5090 dubizzle", "rtx pro 6000 dubizzle",
                  "dgx spark dubizzle", "mac studio m5 max dubizzle")

DISCOVERY_TERMS = (
    "RTX 5090 for sale", "RTX PRO 6000 Blackwell buy", "RTX PRO 5000 Blackwell price",
    "DGX Spark in stock", "Asus Ascent GX10 buy", "Jetson AGX Thor price",
    "Tenstorrent QuietBox buy", "Tenstorrent Blackhole p150 price",
    "Atlas 350 Ascend 950PR buy", "nvfp4 workstation 96GB price",
    "4x RTX 5090 workstation", "RTX PRO 6000 96GB workstation omr OR aed OR sar",
)

KNOWN_HOSTS = ("opensooq.com", "dubizzle.com", "haraj.com.sa", "ebay.", "amazon.",
               "newegg", "aliexpress", "alibaba", "wikipedia", "reddit", "youtube",
               "redditstatic", "x.com", "twitter", "facebook", "instagram",
               "huggingface", "github", "medium.com", "quora", "pinterest",
               "benchlm", "artificialanalysis", "tomshardware", "anandtech",
               "techpowerup", "videocardz", "theverge", "arstechnica", "cnet",
               "forbes", "ndtv", "gsmarena", "nvidia.com", "apple.com")


def _searxng(query: str, engine: str | None = None, pages: int = 1):
    for page_no in range(1, pages + 1):
        q = {"q": query, "format": "json", "pageno": page_no}
        if engine:
            q["engines"] = engine
        try:
            body, _ = get(SEARXNG + "/search?" + urlencode(q), allow_browser=False)
            data = json.loads(body)
        except Exception:
            return
        yield from data.get("results", [])


def dubizzle(sleep: float = 2.0):
    """Dubizzle pages are Imperva-gated everywhere, so this reads the search
    index instead of the site. Only an explicit AED/د.إ marker in the
    snippet counts as a price - the slug digits and model numbers (a title
    with "5090 32GB" in it priced itself at $50,9032 once) are not prices."""
    money = re.compile(
        r"(?:AED|DHS?|درهم|د\.?\s?إ)\s*[:=]?\s*([\d][\d,.]{1,12})"
        r"|([\d][\d,.]{1,12})\s*(?:AED|DHS?|درهم|د\.?\s?إ)", re.I)
    for term in DUBIZZLE_TERMS:
        for r in _searxng(term):
            url = r.get("url") or ""
            if "dubizzle.com" not in url or "/classified/" not in url:
                continue
            text = html.unescape((r.get("title") or "") + " | " + (r.get("content") or ""))
            m = money.search(text)
            if not m:
                continue
            pp = parse_price(m.group(0), "AED")
            if not pp or pp[0] < 100:
                continue
            yield Candidate(source="dubizzle",
                            ext_id=hashlib.sha1(url.encode()).hexdigest()[:12],
                            url=url, title=r.get("title") or "",
                            price=pp[0], currency=pp[1], country="ae",
                            evidence="serp", meta={"engine": "searxng"})
        time.sleep(sleep)


def discovery(max_new_pages: int = 25, sleep: float = 2.0, rotate: bool = True):
    """The dark alleys: search every catalog term, and for each hit on a
    domain we do not already own, load the page and extract any product."""
    try:
        day = int(time.time() // 86400)
    except Exception:
        day = 0
    terms = list(DISCOVERY_TERMS)
    if rotate:
        terms = terms[day % len(terms):] + terms[:day % len(terms)]
    tried: set[str] = set()
    loaded = 0
    for term in terms:
        for r in _searxng(term, pages=2):
            url = r.get("url") or ""
            host = re.sub(r"^www\.", "", url.split("/")[2] if "//" in url else "")
            if not host or any(k in host for k in KNOWN_HOSTS) or host in tried:
                continue
            tried.add(host)
            if loaded >= max_new_pages:
                return
            loaded += 1
            try:
                body, rung = get(url)
            except FetchError:
                continue
            got = extract_page(body, url, evidence=rung)
            yield from got
            time.sleep(sleep)

# ---------------------------------------------------------------- curated retail

RETAIL_PAGES = (
    ("tenstorrent", "https://tenstorrent.com/en/hardware/cards"),
    ("tenstorrent", "https://tenstorrent.com/hardware/tt-quietbox"),
    ("computahardware", "https://computahardware.com/brand/tenstorrent/"),
)


def retail():
    for source, url in RETAIL_PAGES:
        try:
            body, rung = get(url)
        except FetchError:
            continue
        yield from extract_page(body, url, source=source, evidence=rung)
        time.sleep(1.0)


# ================================================== 2026-10 overhaul sources
# Search terms per family: the cheap-VRAM odd hardware is the point, the
# mainstream cards are the yardstick. One list drives every search adapter.
FAMILY_TERMS = (
    "rtx 5090", "rtx pro 6000 blackwell", "rtx pro 5000 blackwell",
    "dgx spark", "ascent gx10", "jetson agx thor",
    "rtx 4090 48gb", "rtx 4090", "rtx 3090", "rtx a6000", "rtx 6000 ada",
    "l40s", "a100 80gb", "quadro rtx 8000", "tesla v100 32gb", "tesla p40",
    "tesla v100s 32gb", "2080 ti 22gb", "rtx 3090 48gb", "tesla a16 64gb",
    "gaudi 3 128gb", "mi325x",
    "mi50 32gb", "mi100", "mi210", "radeon pro w7900", "7900 xtx",
    "ai max 395 128gb", "intel gaudi 2 hl-225h", "habana gaudi2 96gb",
    "arc pro b60", "atlas 300i duo", "nvidia l4 24gb", "rtx 5000 ada",
    "l40s 48gb", "tenstorrent blackhole p150",
    "mac studio 192gb", "mac studio 512gb", "agx orin 64gb",
    "radeon ai pro r9700", "arc pro b70", "radeon pro w7800",
    "rtx 5090 96gb", "rtx 4080 super 32gb", "l20 48gb",
    "rtx pro 5500", "ryzen ai max+ 495", "atlas 350",
    "rtx 3080 20gb", "arc pro b50", "mi350p 144gb",
    "rtx 4500 ada", "rtx a4500 20gb", "rtx 4000 sff ada",
    "rtx pro 2000 blackwell",
)


def _dhgate_items(body: str):
    """DHgate search pages embed the product list as JSON objects."""
    for m in re.finditer(
            r'\{"itemcode":"(\d+)".{0,1500}?"productname":"((?:[^"\\]|\\.)*)"'
            r'.{0,600}?"productDetailUrl":"([^"]+)"', body, re.S):
        code, name, url = m.groups()
        tail = body[m.end():m.end() + 6000]
        pm = re.search(r'"price":"US \$([\d,.]+)', tail)
        if not pm:
            continue
        yield code, _unesc(name), url, float(pm.group(1).replace(",", ""))


def dhgate(sleep: float = 2.0):
    from .fetch import stealth
    for term in FAMILY_TERMS:
        url = ("https://www.dhgate.com/wholesale/search.do?"
               + urlencode({"searchkey": term}))
        try:
            body = stealth(url)
        except Exception as exc:
            print(f"  [dhgate] {term!r}: {str(exc)[:80]}", flush=True)
            continue
        seen = set()
        for code, name, link, price in _dhgate_items(body):
            if code in seen or price < 50:
                continue
            seen.add(code)
            # "US $560.81 - 719.08": the low end is the 1-piece price tier
            yield Candidate(source="dhgate", ext_id=code, url=link, title=name,
                            price=price, currency="USD", country="cn",
                            condition="", evidence="stealth",
                            meta={"term": term, "ship": "intl"})
        time.sleep(sleep)


def alibaba(sleep: float = 1.5, pages: int = 2):
    """Alibaba's gallery JSON service: plain HTTP, no browser, no slider
    captcha (the HTML search earns one after two queries). Prices are USD
    ranges; the HIGH end is the single-unit tier. Offers needing more than
    2 units, or from suppliers under 2 years, are skipped - those are
    wholesale bait, not a card Waleed can order."""
    for term in FAMILY_TERMS:
        for page in range(1, pages + 1):
            url = ("https://open-s.alibaba.com/openservice/"
                   "galleryProductOfferResultViewService?"
                   + urlencode({"searchweb": "Y", "SearchText": term,
                                "page": page}))
            # the service intermittently answers 200 with a gallery shell and
            # no offerList (5-10 of ~50 terms per sweep); the same query a
            # moment later carries it, so retry instead of losing the term
            offers = None
            for attempt in range(3):
                try:
                    body, rung = get(url, allow_browser=False)
                    offers = json.loads(body)["data"]["offerList"]
                    break
                except Exception as exc:
                    err = exc
                    time.sleep(2.0)
            if offers is None:
                print(f"  [alibaba] {term!r}: {type(err).__name__} {str(err)[:80]}",
                      flush=True)
                break
            for o in offers:
                info, tp, sup = o.get("information") or {}, \
                    o.get("tradePrice") or {}, o.get("supplier") or {}
                prices = re.findall(r"[\d,]+(?:\.\d+)?",
                                    (tp.get("price") or "").replace(",", ""))
                moq = re.match(r"(\d+)", tp.get("minOrder") or "1")
                if not prices or (moq and int(moq.group(1)) > 2):
                    continue
                try:
                    years = int(sup.get("supplierYear") or 0)
                except ValueError:
                    years = 0
                if years < 2:
                    continue
                pid = str(info.get("id") or o.get("id") or "")
                title = html.unescape(info.get("puretitle") or
                                      re.sub(r"<[^>]+>", "", info.get("title") or ""))
                yield Candidate(
                    source="alibaba", ext_id=pid,
                    url="https:" + (info.get("productUrl") or "").split("?")[0],
                    title=title, price=float(prices[-1]), currency="USD",
                    country="cn", evidence=rung,
                    meta={"term": term, "ship": "intl",
                          "moq": tp.get("minOrder"), "supplier_years": years,
                          "gold": sup.get("goldSupplier") == "True"})
            time.sleep(sleep)


def yahoojp(sleep: float = 2.0):
    """Yahoo! Auctions Japan: domestic-only sellers, bought through a proxy
    (Buyee/ZenMarket) - which is why it is ranked with a proxy surcharge.
    Uses the buy-now price when there is one, else the current bid. The end
    time travels in the candidate meta: the store tags auctions closing
    inside AUCTION_SNIPE_H as snipe leads and keeps them off the street
    (a bid ending soon closes higher than today's price). The search page
    moved to Next.js (2026-10): items live in __NEXT_DATA__."""
    now = time.time()
    for term in FAMILY_TERMS:
        url = ("https://auctions.yahoo.co.jp/search/search?"
               + urlencode({"p": term, "va": term, "n": 50}))
        try:
            body, rung = get(url, allow_browser=False)
        except FetchError:
            continue
        state = _next_data(body) or {}
        try:
            items = (state["props"]["pageProps"]["initialState"]["search"]
                     ["items"]["listing"]["items"]) or []
        except (KeyError, TypeError):
            print(f"  [yahoojp] {term!r}: no listing in __NEXT_DATA__", flush=True)
            items = []
        for it in items:
            aid, title = it.get("auctionId"), it.get("title")
            bin_ = int(it.get("buyNowPrice") or 0)
            price = int(it.get("price") or 0)
            if not (aid and title and (bin_ or price)):
                continue
            try:
                end = dt.datetime.fromisoformat(it.get("endTime") or "").timestamp()
            except ValueError:
                end = None
            yield Candidate(source="yahoojp", ext_id=aid,
                            url="https://auctions.yahoo.co.jp/jp/auction/" + aid,
                            title=html.unescape(title), price=bin_ or price,
                            currency="JPY", country="jp",
                            condition="new" if it.get("itemCondition") == "NEW"
                            else "used", evidence=rung,
                            meta={"term": term, "ship": "proxy", "bin": bool(bin_),
                                  "end": end})
        time.sleep(sleep)
