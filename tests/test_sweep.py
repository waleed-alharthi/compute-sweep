"""Regression cases from real listings. Run: python -m unittest discover tests"""
from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from fp4sweep import adapters
from fp4sweep.model import Candidate
from fp4sweep.store import (Store, connect, gpu_count, is_machine, load_catalog,
                            match_catalog)

CATALOG = load_catalog()


def family(title: str):
    entry, vram = match_catalog(title, CATALOG)
    if entry is None or vram is None or vram < entry.get("min_vram", 24):
        return None, None
    return entry["id"], vram


class MatcherTest(unittest.TestCase):
    CASES = [
        # laptops: a mobile GPU next to system RAM is not a desktop card
        ('3Year-Lenovo ThinkPad P16 Gen 3 Ultra 9 275HX,16" WQUXGA,RTX Pro 4000,64GB+1TB', None, None),
        ("Dell Pro Max 18 Plus Workstation NVIDIA RTX PRO 4000 64GB MB18250", None, None),
        ("LENOVO THINKPAD P16 G2 192GB RAM RTX 5000ADA WQUXGA TOUCH 2TB", None, None),
        ('Acer Predator PH18-72, 18", I9-14900HX, RTX 4090, 1TB', None, None),
        ("PNY NVIDIA RTX PRO 4000 Blackwell 24GB GDDR7", "rtxpro4000bw", 24),
        # two stock cards are not the 48GB mod
        ("AI Server 2x RTX 3090 FE NVLink 48GB Threadripper PRO 3955WX", "rtx3090", 48),
        ("AI INFERENCE SERVER - Dual RTX 3090 48GB VRAM - 256GB RAM", "rtx3090", 48),
        ("RTX 3090 48GB Turbo dual-slot blower modified", "rtx3090_48", 48),
        ("RTX 4090 48GB dual fan turbo", "rtx4090_48", 48),
        # Strix Halo boxes keyword-stuff GB10
        ("Mini PC Amd Ai Max+395 128gb+2tb Gb10 128gb Mini Desktop", "strixhalo", 128),
        ("Bosgame M5 AI Mini Desktop Ryzen AI Max+ 395 WIFI 7 PC 128G LPPDDR5 2TB", "strixhalo", 128),
        ("NVIDIA DGX Spark 4TB Founders Edition", "dgxspark", 128),
        ("NVIDIA Jetson Thor Series T4000 Module Edge computer", "jetsonthor", 64),
        ("Original Jetson AGX Thor 128GB Developer Kit T5000", "jetsonthor", 128),
        # memory mods vs PCs with system RAM
        ("High Performance NVIDIA RTX 5090 96GB AI GPU Graphic Card", "rtx5090_96", 96),
        ("Ryzen 9 9950X3D2 + RTX 5090 + 96GB + 4TB AI/Gaming", "rtx5090", 32),
        ("RTX 5090 Gaming PC i9 14900K 96GB DDR5 RAM 4TB", "rtx5090", 32),
        ("RTX 4080s 32G Turbo Edition Rtx 4080 Super 32GB", "rtx4080_32", 32),
        ("Hot selling RTX 4080 32G New Turbo Edition", "rtx4080_32", 32),
        ("Komputer do grania RTX 4080, AMD 9800x3d, x870e, 32 gb", None, None),
        ("NVIDIA GeForce RTX 4080 Super Turbo 32GB 2SLOT GDDR6X Graphics Card", "rtx4080_32", 32),
        ("Lenovo Legion Tower 7i Gen 8 i9-14900KF 32GB 1TB RTX 4080 SUPER", None, None),
        ("RTX 4080 SUPER 16GB 32GB RAM gaming PC", None, None),
        # families added 2026-10-31
        ("New Spot Tesla L20 48GB GPU Deep Learning", "l20", 48),
        ("A800 Tensor Core GPU SXM4 80GB", "a100", 80),
        ("AMD Radeon PRO W7800 AI TOP 32GB GPU Graphics card", "w7800", 32),
        ("AMD Radeon PRO W7800 48GB", "w7800", 48),
        ("Used Pro W6800 for AMD Radeon 32GB GDDR6 256bit", "w6800", 32),
        ("GIGABYTE Radeon AI PRO R9700 AI TOP 32G Graphics Card", "r9700", 32),
        ("ASRock AMD Radeon AI PRO R9600D Passive 32GB", "r9600d", 32),
        ("MAXSUN Intel Arc Pro B70 32G Turbo GDDR6", "arcb70", 32),
        ("Intel Arc Pro B60 24GB", "arcb60", 24),
        # tenstorrent's own store names
        ("p150b", "tenstorrent", 32),
        ("Blackhole® p100a", "tenstorrent", 28),
        ("Wormhole™ n300 Series", "tenstorrent", 24),
        ("TT-QuietBox® 2 (Blackhole®)", "tenstorrent", 128),
        ("TT-QuietBox®", "tenstorrent", 96),
        ("n150s", None, None),
        ("NVIDIA Tesla P100 16GB", None, None),
        # families added 2026-11-05
        ("PNY NVIDIA RTX PRO 5500 Blackwell Workstation Edition 84GB GDDR7", "rtxpro5500bw", 84),
        ("NVIDIA RTX PRO 5000 Blackwell 48GB", "rtxpro5000bw", 48),
        ('ASUS ProArt P16 16" WQUXGA OLED Laptop NVIDIA RTX Spark N1X 128GB', "rtxspark", 128),
        ("Microsoft Surface RTX Spark Dev Box 128GB", "rtxspark", 128),
        ("Dell XPS 16 NVIDIA RTX Spark N1X 64GB LPDDR5X 1TB", "rtxspark", 64),
        ("NVIDIA DGX Spark 64GB Founders Edition 2TB", "dgxspark", 64),
        ("NVIDIA DGX Spark 128GB 4TB", "dgxspark", 128),
        ("GMKtec EVO-X5 Pro AMD Ryzen AI Max+ PRO 495 192GB LPDDR5X 2TB", "gorgonhalo", 192),
        ("Minisforum Ryzen AI Max+ 395 128GB", "strixhalo", 128),
        ("Apple Mac mini M5 Pro 64GB 1TB", "macmini", 64),
        ("Mac mini M4 Pro 24GB 512GB SSD", "macmini", 24),
        ("Mac mini M6 16GB 256GB SSD", None, None),
        ("Huawei Atlas 350 Ascend 950PR 112GB AI accelerator", "atlas350", 112),
        ("Huawei Atlas 300I Duo 96GB", "atlas300i", 96),
        ("NVIDIA Jetson AGX Thor Dev Kit 128GB T5000 Blackwell Edge AI Robotics", "jetsonthor", 128),
        ("Newest RTX 5090 Turbo 96gb Graphics Card Gpu 5090 Video Card", "rtx5090_96", 96),
        ("Mac Studio 2025 M4 Max 14-Core CPU 32-Core GPU 36GB 1TB", "macstudio", 36),
        ("Apple Mac Studio M5 Ultra 256GB 2TB", "macstudio", 256),
    ]

    def test_cases(self):
        for title, fam, vram in self.CASES:
            with self.subTest(title=title):
                self.assertEqual(family(title), (fam, vram))


class GpuCountTest(unittest.TestCase):
    def test_counts(self):
        for title, n in [
            ("New 10 PCs Radeon Instinct Mi50 32GB", 10),
            ("Ryzen AI Max+ 395 Computer WIFI 7 PC 128G", 1),
            ("NVIDIA DGX Spark 128GB - NEW/SEALED - 4 UNITS AVAILABLE", 1),
            ("Lot of 4 units RTX 3090", 4),
            ("4x RTX 5090 workstation", 4),
            # a brand and a product word sit between the count and the part
            ("4x NVIDIA Quadro RTX 6000 24GB Liquid-Cooled GPU Array", 4),
            ("Supermicros SYS-820GH-TNR2 8U Server 8x Intel Gaudi 2", 8),
            ("2x AMD Radeon Instinct MI50 32GB", 2),
            # four drives beside one card is still one card
            ("RTX 4090 24GB 4x 480GB SSD", 1),
            ("RTX A6000 48GB 300W Dual-slot", 1),
        ]:
            with self.subTest(title=title):
                self.assertEqual(gpu_count(title), n)


def _page(items: list[dict]) -> str:
    state = {"props": {"pageProps": {"initialState": {"search": {
        "items": {"listing": {"items": items}}}}}}}
    return ('<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(state) + "</script></html>")


class YahooJpTest(unittest.TestCase):
    def test_next_data(self):
        soon = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 3600))
        later = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 86400 * 2))
        page = _page([
            {"auctionId": "x1", "title": "RTX 3090 24GB", "price": 200000,
             "buyNowPrice": None, "endTime": later, "itemCondition": "USED40"},
            {"auctionId": "z2", "title": "RTX 3090 未開封", "price": 226900,
             "buyNowPrice": 226900, "endTime": soon, "itemCondition": "NEW"},
            {"auctionId": "p3", "title": "RTX 3090 ending", "price": 10000,
             "buyNowPrice": None, "endTime": soon},
        ])
        with mock.patch.object(adapters, "FAMILY_TERMS", ("rtx 3090",)), \
                mock.patch.object(adapters, "get", return_value=(page, "direct")):
            got = list(adapters.yahoojp(sleep=0))
        self.assertEqual([(c.ext_id, c.price, c.condition) for c in got],
                         [("x1", 200000, "used"), ("z2", 226900, "new"),
                          ("p3", 10000, "used")])
        # the end time travels in meta for the store's snipe tagging: p3 is
        # a pure auction closing in an hour, i.e. a snipe lead, not a skip
        self.assertIsNotNone(got[2].meta.get("end"))
        self.assertFalse(got[2].meta.get("bin"))
        self.assertIsNotNone(got[0].meta.get("end"))
        self.assertTrue(got[1].meta.get("bin"))
        self.assertEqual(got[0].currency, "JPY")


class AmazonTest(unittest.TestCase):
    def test_title_is_brand_plus_label_not_stars(self):
        blk = ('data-asin="B0GLHB6D3W" x><h2 class="a-size-mini"><span>PNY</span></h2>'
               '<h2 aria-label="NVIDIA RTX PRO 6000 Blackwell Max-Q Workstation" '
               'class="a-text-normal"><span>NVIDIA RTX PRO 6000</span></h2>'
               '<span class="a-icon-alt">4.6 out of 5 stars</span>'
               '<span class="a-offscreen">$8,565.00</span>')
        with mock.patch.object(adapters, "_browserless", return_value=blk), \
                mock.patch("time.sleep"):
            got = list(adapters.amazon(sleep=0))
        self.assertTrue(got)
        self.assertEqual(got[0].title,
                         "PNY NVIDIA RTX PRO 6000 Blackwell Max-Q Workstation")
        self.assertEqual(got[0].price, 8565.0)


class RematchTest(unittest.TestCase):
    def _store(self, title, catalog_id, vram, units=1, usd=3000.0):
        db = connect(":memory:")
        store = Store(db)
        store.upsert(Candidate(source="t", ext_id="1", url="u", title=title,
                               price=usd, currency="USD"), CATALOG)
        db.execute("UPDATE listings SET catalog_id=?, vram=?, units=?, verdict='yes' "
                   "WHERE key='t:1'", (catalog_id, vram, units))
        db.commit()
        return db, store

    def test_moved_family_is_regated(self):
        db, store = self._store("Mini PC Ai Max+395 128gb Gb10", "dgxspark", 128)
        store.rematch(CATALOG)
        r = db.execute("SELECT catalog_id, verdict, matched FROM listings").fetchone()
        self.assertEqual((r[0], r[1], r[2]), ("strixhalo", None, 1))

    def test_laptop_leaves_the_board(self):
        db, store = self._store('ThinkPad P16 16" RTX PRO 4000 64GB', "rtxpro4000bw",
                                64, usd=4800.0)
        db.execute("UPDATE listings SET matched=1")
        store.rematch(CATALOG)
        self.assertEqual(db.execute("SELECT matched FROM listings").fetchone()[0], 0)

    def test_gate_units_survive_for_same_family(self):
        # 4 UNITS AVAILABLE at $3,500 each: the gate said 1, the floor holds
        db, store = self._store("NVIDIA DGX Spark 128GB GB10 - 4 UNITS AVAILABLE",
                                "dgxspark", 128, units=1, usd=3500.0)
        store.rematch(CATALOG)
        r = db.execute("SELECT matched, verdict FROM listings").fetchone()
        self.assertEqual((r[0], r[1]), (1, "yes"))

    def test_upsert_regates_on_family_change(self):
        db, store = self._store("Mini PC Ai Max+395 128gb Gb10", "dgxspark", 128)
        store.upsert(Candidate(source="t", ext_id="1", url="u",
                               title="Mini PC Ai Max+395 128gb Gb10",
                               price=3000.0, currency="USD"), CATALOG)
        r = db.execute("SELECT catalog_id, verdict FROM listings").fetchone()
        self.assertEqual((r[0], r[1]), ("strixhalo", None))


class _FakeStore:
    def __init__(self, n):
        self.rows = [{"key": f"k{i}", "source": "ebay", "title": f"t{i}",
                      "price": 1.0, "currency": "USD"} for i in range(n)]
        self.judged = {}

    def pending_verdicts(self, limit):
        return [r for r in self.rows if r["key"] not in self.judged][:limit]

    def set_verdict(self, key, ok, *a):
        self.judged[key] = ok


class FloorTest(unittest.TestCase):
    """A family's floor is the floor for THIS title: floor_usd corrected by
    floor_overrides. Quadro RTX 6000 24GB / Titan RTX share the Quadro RTX
    8000 patterns but trade far under its 48GB floor, and the gate reading
    floor_usd raw vetoed 150 real cards (2026-12-01)."""

    def _store(self, title, usd):
        db = connect(":memory:")
        store = Store(db)
        store.upsert(Candidate(source="t", ext_id="1", url="u", title=title,
                               price=usd, currency="USD"), CATALOG)
        return db, store

    def test_variant_floor_passes_the_24gb_card(self):
        db, store = self._store("NVIDIA TITAN RTX 24GB GDDR5 PCI-E Graphics Card",
                                1294.0)
        self.assertEqual(db.execute("SELECT matched FROM listings").fetchone()[0], 1)
        store.set_verdict("t:1", True, 1, 24, "Turing 24GB card", "test")
        self.assertEqual(db.execute("SELECT verdict FROM listings").fetchone()[0],
                         "yes")

    def test_family_floor_still_blocks_the_48gb_bait(self):
        db, store = self._store("NVIDIA Quadro RTX 8000 48GB GDDR6 Graphics Card",
                                3200.0)
        db.execute("UPDATE listings SET usd=900.0")   # price fell under the floor
        store.set_verdict("t:1", True, 1, 48, "Quadro RTX 8000", "test")
        self.assertEqual(db.execute("SELECT verdict FROM listings").fetchone()[0],
                         "no")

    def test_a_page_price_under_the_floor_leaves_the_board(self):
        # the bless was made against the search card's price; when the item
        # page names a cheaper option the floor has to be re-applied
        db, store = self._store("NVIDIA Quadro RTX 6000 24GB GDDR6 Graphics Card",
                                1100.0)
        store.set_verdict("t:1", True, 1, 24, "Turing 24GB card", "test")
        self.assertEqual(db.execute("SELECT verdict FROM listings").fetchone()[0],
                         "yes")
        store.set_page("t:1", True, "option price", 28.0)
        row = db.execute("SELECT verdict, needs FROM listings").fetchone()
        self.assertEqual(row[0], "no")
        self.assertEqual(row[1], "page price under floor")

    def test_condition_words_do_not_reject_a_real_mac(self):
        # used-hardware copy says "surface scuffs" all day; only the Microsoft
        # product line may veto an Apple machine, and every pattern in the
        # catalog must survive YAML escaping ("\b" is a backspace in YAML)
        for t in ["Apple Mac mini M4 Pro 24GB 512GB SSD - surface scuffing",
                  "MacBook Pro 16-inch M4 Max 128GB, no surface scratches"]:
            with self.subTest(title=t):
                self.assertIsNotNone(match_catalog(t, CATALOG)[0])
        self.assertIsNone(match_catalog(
            "Microsoft Surface Laptop 15 24GB RTX A1000", CATALOG)[0])
        for e in CATALOG:
            for key in ("patterns", "loose", "reject"):
                for p in e.get(key) or []:
                    if any(ord(ch) < 0x20 for ch in p):
                        self.fail(f"{e['id']} {key}: unescaped control char "
                                  f"in {p!r}")

    def test_bare_brand_words_reject_the_wrong_gaudi(self):
        # "gaudi\b(?!\s*3)" also matches the Italian BURNER brand and an
        # Artemide chair sold as design lighting
        self.assertIsNone(match_catalog(
            "Wholesale Industrial Gaudi Diesel Oil Burner Heater Two-Stage",
            CATALOG)[0])
        self.assertIsNone(match_catalog("ArtemideのGaudi chair2脚セット",
                                       CATALOG)[0])
        self.assertEqual(match_catalog(
            "Intel Gaudi 2 96GB HBM2 HL-225H AI OCP Accelerator Module",
            CATALOG)[0]["id"], "gaudi2")

    def test_apple_families_reject_other_brands(self):
        # an OLX trade ad: a Predator laptop "Zamiana na macbook pro" = swap
        # for a MacBook Pro, not a MacBook
        self.assertIsNone(match_catalog(
            "Predator Helios 16 AI OLED Laptop gamingowy RTX 5090 64Gb Ram "
            "Zamiana na macbook pro możliwa", CATALOG)[0])
        self.assertEqual(match_catalog(
            "Apple Mac mini M4 Pro 24GB 512GB SSD", CATALOG)[0]["id"], "macmini")


class TrendsTest(unittest.TestCase):
    """The sparkline is a per-CARD price: a lot is priced as a lot."""

    def _row(self, ext, title, usd, units):
        db = connect(":memory:")
        store = Store(db)
        store.upsert(Candidate(source="t", ext_id=ext, url="u", title=title,
                              price=usd, currency="USD"), CATALOG)
        db.execute("UPDATE listings SET units=?, verdict='yes' WHERE key=?",
                   (units, f"t:{ext}"))
        db.commit()
        return db, store

    def test_lot_is_divided_by_its_unit_count(self):
        # the live bug: an "8x Gaudi 2" server at $100,000 drew the Gaudi 2
        # series at $100,000, which is not what one accelerator costs
        _, store = self._row("1", "Intel Gaudi 2 HL-225H 96GB HL225", 80000.0, 8)
        series = store.product_trends(days=3)["Intel Gaudi 2"]
        self.assertEqual(series[-1], 10000.0)

    def test_single_card_is_untouched(self):
        _, store = self._row("1", "Intel Gaudi 2 HL-225H 96GB HL225", 1749.0, 1)
        series = store.product_trends(days=3)["Intel Gaudi 2"]
        self.assertEqual(series[-1], 1749.0)

    def test_a_whole_server_leaves_the_line_empty(self):
        # the live bug (2026-12-01): an 8x Gaudi Supermicro at $100,000 drew
        # the Gaudi 2 line at $12,500 for ten days, beside a real $1,749 card
        # and a -86% crash that never happened. A family with no card price
        # draws a gap, never a machine.
        db, store = self._row("1", "Supermicros SYS-820GH-TNR2 8U Server"
                                   " 8x Intel Gaudi 2", 100000.0, 8)
        self.assertEqual(db.execute("SELECT whole FROM listings").fetchone()[0], 1)
        self.assertIsNone(store.product_trends(days=3).get("Intel Gaudi 2"))


class StreetMediansTest(unittest.TestCase):
    def test_the_street_median_ignores_machines(self):
        # the item-page check calls a price "suspiciously under the street"
        # using this median, so machines would make the gate looser than the
        # board: RTX 5000 Ada measured 247.8 $/GB with PCs in the pool
        from fp4sweep.pagecheck import medians
        rows = [{"catalog_id": "x", "verdict": "yes", "landed_per_gb": 100.0,
                 "whole": 0},
                {"catalog_id": "x", "verdict": "yes", "landed_per_gb": 110.0,
                 "whole": 0},
                {"catalog_id": "x", "verdict": "yes", "landed_per_gb": 120.0,
                 "whole": 0},
                {"catalog_id": "x", "verdict": "yes", "landed_per_gb": 40.0,
                 "whole": 1}]
        self.assertEqual(medians(rows), {"x": 110.0})


class GateLoopTest(unittest.TestCase):
    def _reply(self, n):
        return json.dumps([{"i": i, "ok": True, "units": 1, "vram_total": 32,
                            "vram_unit": 32} for i in range(n)])

    def test_empty_reply_falls_through_to_the_fallback(self):
        from fp4sweep import verify
        calls = []

        def call(prompt, model):
            calls.append(model)
            return "" if model == verify.MODEL else self._reply(prompt.count("[ebay]"))
        store = _FakeStore(20)
        with mock.patch.object(verify, "_call", side_effect=call), \
                mock.patch("time.sleep"):
            ok, bad = verify.run(store, batch=20, max_batches=1)
        self.assertEqual((ok, bad), (20, 0))
        self.assertEqual(calls, [verify.MODEL, verify.FALLBACK])

    def test_a_batch_no_model_answers_is_split_not_resent(self):
        from fp4sweep import verify
        sizes = []

        def call(prompt, model):
            n = prompt.count("[ebay]")
            sizes.append(n)
            return "" if n > 5 else self._reply(n)  # only small batches get through
        store = _FakeStore(20)
        with mock.patch.object(verify, "_call", side_effect=call), \
                mock.patch("time.sleep"):
            ok, _ = verify.run(store, batch=20, max_batches=6)
        self.assertEqual(ok, 20)
        self.assertEqual(sizes, [20, 20, 5, 5, 5, 5])

    def test_a_timing_out_primary_stops_leading(self):
        from fp4sweep import verify
        calls = []

        def call(prompt, model):
            calls.append(model)
            if model == verify.MODEL:
                raise TimeoutError()
            return self._reply(prompt.count("[ebay]"))
        store = _FakeStore(60)
        with mock.patch.object(verify, "_call", side_effect=call), \
                mock.patch("time.sleep"):
            self.assertEqual(verify.run(store, batch=20, max_batches=3), (60, 0))
        self.assertEqual(calls, [verify.MODEL, verify.FALLBACK,
                                 verify.FALLBACK, verify.FALLBACK])

    def test_dead_gateway_stops_the_run(self):
        from fp4sweep import verify
        store = _FakeStore(120)
        with mock.patch.object(verify, "_call", side_effect=OSError("down")) as c, \
                mock.patch("time.sleep"):
            self.assertEqual(verify.run(store, batch=20, max_batches=6), (0, 0))
        self.assertEqual(c.call_count, 6)  # 3 judgements x 2 models


def _fixture(name: str) -> str:
    import gzip
    from pathlib import Path
    return gzip.open(Path(__file__).parent / "fixtures" / name, "rt").read()


class PageParseTest(unittest.TestCase):
    """Real item pages captured 2026-11-05."""

    def test_aliexpress_zero_sold_dgx_spark(self):
        from fp4sweep.pagecheck import parse_aliexpress
        f = parse_aliexpress(_fixture("ae-dgxspark-0sold.html.gz"))
        self.assertFalse(f["dead"])
        self.assertEqual(f["sold"], 0)
        self.assertEqual(f["store"], "Canvas HHH Store")
        self.assertEqual(f["followers"], 88)
        self.assertEqual(f["price"], "OMR1,080.54")

    def test_aliexpress_delisted(self):
        from fp4sweep.pagecheck import parse_aliexpress
        self.assertTrue(parse_aliexpress(_fixture("ae-delisted.html.gz"))["dead"])

    def test_aliexpress_sold_count(self):
        from fp4sweep.pagecheck import parse_aliexpress
        h = '<span class="reviewer--sold--ytPeoEy">1,234 sold</span>'
        self.assertEqual(parse_aliexpress(h)["sold"], 1234)
        h = '<span class="reviewer--sold--ytPeoEy">5K+ sold</span>'
        self.assertEqual(parse_aliexpress(h)["sold"], 5000)

    def test_dhgate_store_and_options(self):
        from fp4sweep.pagecheck import option_for, parse_dhgate
        f = parse_dhgate(_fixture("dhgate-szbox-multisku.html.gz"))
        self.assertEqual((f["positive"], f["orders"]), (66.7, 5))
        self.assertEqual(f["price"], "US $1,888.65")
        self.assertEqual(len(f["options"]), 20)
        hits, needed = option_for(f["options"], 128)
        self.assertTrue(needed)
        self.assertEqual(hits[0], "US-LPDDR5 128GB 4TB")

    def test_alibaba_live_page_whose_reviews_say_unavailable(self):
        from fp4sweep.pagecheck import parse_alibaba
        f = parse_alibaba(_fixture("alibaba-live-review-mentions-unavailable.html.gz"))
        self.assertFalse(f["dead"])
        self.assertEqual((f["rating"], f["ratings"]), (4.7, 48))

    def test_alibaba_store_rating(self):
        from fp4sweep.pagecheck import parse_alibaba
        f = parse_alibaba(_fixture("alibaba-p40-rated.html.gz"))
        self.assertEqual((f["rating"], f["ratings"], f["years"]), (4.4, 95, 7))


class PageJudgeTest(unittest.TestCase):
    def test_option_for(self):
        from fp4sweep.pagecheck import option_for
        self.assertEqual(option_for(["24GB"], 24), ([], False))
        self.assertEqual(option_for(["Black", "White"], 32), ([], False))
        # only smaller memory on offer: the 128GB in the title is not for sale
        self.assertEqual(option_for(["US-LPDDR5 64GB 2TB", "US-LPDDR5 64GB 4TB"], 128),
                         ([], True))
        # storage sizes are not memory
        self.assertEqual(option_for(["128GB 1TB SSD", "128GB 2TB SSD"], 128), ([], False))

    def test_judge(self):
        from fp4sweep.pagecheck import judge
        ae0 = {"dead": False, "sold": 0}
        self.assertFalse(judge("aliexpress", ae0, 22.0, 27.0, None, False)[0])
        self.assertTrue(judge("aliexpress", ae0, 30.0, 27.0, None, False)[0])   # at/above street
        self.assertTrue(judge("aliexpress", {"sold": 40}, 22.0, 27.0, None, False)[0])
        self.assertFalse(judge("dhgate", {"orders": 500}, 30.0, 27.0, None, True)[0])
        self.assertTrue(judge("dhgate", {"orders": 500}, 30.0, 27.0, 3155.0, True)[0])
        self.assertFalse(judge("alibaba", {"dead": True}, 30.0, 27.0, None, False)[0])
        self.assertTrue(judge("alibaba", {"ratings": 95}, 10.0, 27.0, None, False)[0])


class StreetRowTest(unittest.TestCase):
    def test_family_row_is_the_cheapest_single_unit(self):
        from fp4sweep.run import _street_rows
        rows = [{"product": "W6800", "units": 25, "key": "lot", "whole": 0},
                {"product": "W6800", "units": 1, "key": "one", "whole": 0},
                {"product": "MI50", "units": 10, "key": "mi50lot", "whole": 0}]
        self.assertEqual([r["key"] for r in _street_rows(rows)], ["one", "mi50lot"])

    def test_a_complete_pc_never_prices_a_card_family(self):
        # "XIDAX Gaming R9 9950X3D + RTX 5090 + 4TB SSD" is a real machine at a
        # real price; it is not what a 32GB card costs (2026-12-01: families
        # price cards, complete machines live in SERVERS)
        from fp4sweep.run import _cards, _servers, _street_rows
        pc = {"product": "RTX 5090", "units": 1, "key": "pc", "whole": 1,
              "title": "XIDAX Gaming AMD RYZEN 9 9950X3D NVIDIA RTX 5090",
              "model": "", "verdict": "yes", "source": "ebay",
              "landed_usd": 2300.0}
        card = {"product": "RTX 5090", "units": 1, "key": "card", "whole": 0,
                "title": "ASUS TUF Gaming GeForce RTX 5090 32GB OC Edition",
                "model": "", "verdict": "yes", "source": "ebay",
                "landed_usd": 2430.0}
        rows = [pc, card]
        self.assertEqual([r["key"] for r in _cards(rows)], ["card"])
        self.assertEqual([r["key"] for r in _street_rows(rows)], ["card"])
        self.assertEqual([r["key"] for r in _servers(rows)], ["pc"])

    def test_street_n_counts_cards_not_machines(self):
        # the n beside a family row is that family's verified CARD count; a
        # complete PC filed in the family (whole=1) lives in SERVERS, and
        # 2026-12-17 it was inflating a new family's n by 80 HP workstations
        import tempfile
        from pathlib import Path
        from fp4sweep import run
        db = connect(":memory:")
        store = Store(db)
        for eid, title, usd in [
            ("1", "ABS Gaming PC Core i7 14700K RTX 4090 24GB 2TB SSD", 2300.0),
            ("2", "ASUS TUF GeForce RTX 4090 24GB Used Working", 2500.0),
        ]:
            store.upsert(Candidate(source="t", ext_id=eid, url="u", title=title,
                                   price=usd, currency="USD"), CATALOG)
            store.set_verdict(f"t:{eid}", True, 1, 24, "RTX 4090 card", "test")
        name = next(f["name"] for f in CATALOG if f["id"] == "rtx4090")
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(run, "EXPORT_PATH", Path(td) / "market.json"):
            run.export(db)
            payload = json.loads((Path(td) / "market.json").read_text())
        rows = [s for s in payload["street"] if s["product"] == name]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["n"], 1)


class MachineTest(unittest.TestCase):
    def test_a_pc_in_a_card_family_is_flagged_and_prices_nothing(self):
        db = connect(":memory:")
        store = Store(db)
        for eid, title, usd in [
            ("1", "ABS Gaming PC Core i7 14700K RTX 4090 24GB 2TB SSD", 2300.0),
            ("2", "ASUS TUF GeForce RTX 4090 24GB Used Working", 2500.0),
        ]:
            store.upsert(Candidate(source="t", ext_id=eid, url="u", title=title,
                                   price=usd, currency="USD"), CATALOG)
            store.set_verdict(f"t:{eid}", True, 1, 24, "RTX 4090 card", "test")
        rows = {r["key"]: r for r in store.active()}
        self.assertEqual(rows["t:1"]["whole"], 1)
        self.assertEqual(rows["t:2"]["whole"], 0)
        from fp4sweep.run import _street_rows
        self.assertEqual([r["key"] for r in _street_rows(store.active())], ["t:2"])

    def test_setup_ads_and_bare_cpu_models_are_machines(self):
        # run-4 gaps: hyphenated "Gaming-PC" and bare CPU models without a
        # brand word named complete setups the regex read as cards
        from fp4sweep.store import WANTED_RE
        for title in ("High-End Gaming-PC RTX 5090 - White RGB Edition",
                      "Ultimate RTX 5090 White Gaming Setup 9950X3D 64GB DDR5",
                      "High-End Gaming-PC | RTX 5090 Suprim SOC | 9800 X3D",
                      "High-End Gaming-PC ASUS RTX 5090 Astral 9950X3D 96GB RAM"):
            with self.subTest(title=title):
                self.assertTrue(is_machine(
                    {"id": "rtx5090"}, title), title)
        # the new CPU tokens must not eat GPU SKUs that start the same
        for title in ("Sapphire PULSE Radeon RX 7900 XT 20GB GDDR6",
                      "ASUS TUF GeForce RTX 5090 32GB OC Edition"):
            with self.subTest(title=title):
                self.assertFalse(is_machine({"id": "rx7900xtx"}, title), title)
        # wanted ads carry emoji prefixes: "Suche" was anchored to the line
        # start and the ads sailed through
        self.assertTrue(WANTED_RE.search("❌Suche Gaming-PC mit RTX 5090 ❌"))
        self.assertTrue(WANTED_RE.search("Suche Gaming-PC mit RTX 5090"))
        self.assertFalse(WANTED_RE.search("RTX 5090 Gaming PC 5000 Euro"))

    def test_z2_mini_workstations_are_machines(self):
        # HP Z2 Mini G1i with a named GPU is a complete workstation, not a
        # card (2026-12-17: it sat in the RTX 4000 SFF family with whole=0);
        # the G1a Strix Halo boxes stay exempt because the family IS a box
        entry = next(f for f in CATALOG if f["id"] == "rtx4000sffada")
        self.assertTrue(is_machine(
            entry, "HP Z2 Mini G1i Desktop, Ultra 7, 64 GB DDR5, 1 TB SSD, "
                   "NVIDIA RTX 4000 SFF ADA"))
        sh = next(f for f in CATALOG if f["id"] == "strixhalo")
        self.assertFalse(is_machine(
            sh, "HP Z2 Mini G1a Ryzen AI Max+ PRO 395 128GB RAM 1TB SSD"))

    def test_machines_are_named_as_machines(self):
        # every title here is a live row the board was pricing as a card
        for title in [
            "XIDAX Gaming AMD RYZEN 9 9950X3D NVIDIA RTX 5090 32GB DDR5 RAM+4TB SSD",
            "Intel Ultra 9 285K HP OMEN 45L AI Desktop RTX 5090 192GB DDR5 Gaming PC",
            "Sapphire AMD RADYON RX 7900 XTX Ultra Platinum Gaming Desktop Computer",
            "SFF PC 14.3L with Handle | Ryzen 5 7600x, Arc Pro B50, 32GB DDR5",
            "NZXT Gaming Desktop Tower Ryzen 7 3700x RTX 3090 24GB 1TB SSD Win10",
            "Dell Alienware X16 R1 240Hz QHD+ i9-13900HK 32GB 1TB RTX 4090",
            "Dell PowerEdge R740xd GPU Server 4x RTX A6000 48GB Graphics",
            "Supermicros SYS-820GH-TNR2 8U Server 8x Intel Gaudi 2 Accelerator",
            "ASUS ROG NUC16JNK Mini PC Ultra9-290HX RTX 5090 32GB",
            "HIGH END WORKSTATION / GAMING COMPUTER - 2TB - 128GB DDR4 RTX 3090",
            "TT-QuietBox 2 (Blackhole) 128GB AI Inference Box",
        ]:
            with self.subTest(title=title):
                entry = match_catalog(title, CATALOG)[0]
                self.assertIsNotNone(entry, "title matches no family")
                self.assertTrue(is_machine(entry, title))

    def test_cards_are_not_machines(self):
        # sellers stuff "Gaming Pc" and "Desktop" into ordinary card listings;
        # saying what the item is (a graphics card) settles it
        for title in [
            "Hot Sale Rtx 2080Ti 22g Gaming Pc GeForce Rtx2080 Graphics Card",
            "MSI RX 7900 XTX GAMING TRIO CLASSIC 24G Graphics Card High Performance",
            "New RTX 3080 20GB GDDR6X 320bit Graphics Card with 3 Fans Desktop",
            "MSI GeForce RTX 3090 SUPRIM X 24G \u30b2\u30fc\u30df\u30f3\u30b0"
            "\u30b0\u30e9\u30d5\u30a3\u30c3\u30af\u30ab\u30fc\u30c9",
            "NVIDIA RTX 6000 Ada 48GB GPU GDDR6 PCIe 4.0 x16 Graphics Card",
            # "Desktop PCI Express" is not a desktop PC: read that way it ate
            # two live RTX PRO 6000 Blackwell 96GB cards
            "NVIDIA RTX PRO 6000 Blackwell Workstation Edition 96GB GDDR7 ECC"
            " Desktop PCI Express Pro 6000 Deep Learning AI Inference",
            "NVIDIA DGX Spark 128GB Desktop AI Supercomputer GB10",
            "Apple Mac Studio M2 Max 32GB 1TB SSD",
            "AMD Ryzen AI Max+ 395 128GB Mini PC Radeon 8060S",
        ]:
            with self.subTest(title=title):
                entry = match_catalog(title, CATALOG)[0]
                self.assertIsNotNone(entry, "title matches no family")
                self.assertFalse(is_machine(entry, title))


class PageRunTest(unittest.TestCase):
    def _db(self):
        db = connect(":memory:")
        store = Store(db)
        rows = [("aliexpress", "1", "NVIDIA DGX Spark 128GB", 2800.0),
                ("dhgate", "2", "NVIDIA DGX Spark 128GB GB10", 3000.0),
                ("ebay", "3", "NVIDIA DGX Spark 128GB Founders", 3200.0),
                ("ebay", "4", "NVIDIA DGX Spark 128GB new", 3400.0)]
        for src, i, t, usd in rows:
            store.upsert(Candidate(source=src, ext_id=i, url=f"https://x/{i}", title=t,
                                   price=usd, currency="USD"), CATALOG)
        db.execute("UPDATE listings SET verdict='yes'")
        db.commit()
        return db, store

    def test_drop_then_next_cheapest_gets_checked(self):
        from fp4sweep import pagecheck
        from fp4sweep.run import board
        db, store = self._db()
        seen = []

        def fake(store_, factory, row, median):
            seen.append(row["key"])
            if row["source"] == "aliexpress":
                return False, "unproven seller", None
            return True, "page ok", 3155.0  # the 128GB option's price
        with mock.patch.object(pagecheck, "check_row", side_effect=fake):
            self.assertEqual(pagecheck.run(store, board, None, budget=10), (1, 1))
        self.assertEqual(seen, ["aliexpress:1", "dhgate:2"])
        keys = [r["key"] for r in store.active()]
        self.assertNotIn("aliexpress:1", keys)
        r = db.execute("SELECT usd, page_ok FROM listings WHERE key='dhgate:2'").fetchone()
        self.assertEqual((r[0], r[1]), (3155.0, 1))
        # the next sweep sees the same card: the option price holds, no fake drop
        store.upsert(Candidate(source="dhgate", ext_id="2", url="https://x/2",
                               title="NVIDIA DGX Spark 128GB GB10", price=3000.0,
                               currency="USD"), CATALOG)
        r = db.execute("SELECT usd, page_ok FROM listings WHERE key='dhgate:2'").fetchone()
        self.assertEqual((r[0], r[1]), (3155.0, 1))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM price_events "
                                    "WHERE key='dhgate:2'").fetchone()[0], 0)
        # a new card price voids the check
        store.upsert(Candidate(source="dhgate", ext_id="2", url="https://x/2",
                               title="NVIDIA DGX Spark 128GB GB10", price=2900.0,
                               currency="USD"), CATALOG)
        r = db.execute("SELECT usd, page_ok, page_ts FROM listings WHERE key='dhgate:2'").fetchone()
        self.assertEqual((r[0], r[1], r[2]), (2900.0, None, None))

    def test_a_page_that_will_not_load_is_retried_later_not_dropped(self):
        from fp4sweep import pagecheck
        from fp4sweep.run import board
        db, store = self._db()
        with mock.patch.object(pagecheck, "check_row", side_effect=TimeoutError()):
            self.assertEqual(pagecheck.run(store, board, None, budget=10), (0, 0))
        self.assertIn("aliexpress:1", [r["key"] for r in store.active()])


class EbayKeyTest(unittest.TestCase):
    """The Browse API answers itemId "v1|<numeric>|0"; the write key must be
    the NUMERIC id or the same item exists under two keys (the 2026-12-01
    re-key incident: 3,662 live duplicates, verdicts and history orphaned)."""

    ITEM = {"itemId": "v1|100833522147|0", "title": "RTX 3090 24GB",
            "price": {"value": "500.00", "currency": "USD"},
            "conditionDescription": "used",
            "itemLocation": {"country": "US"},
            "link": {"href": "https://www.ebay.com/itm/100833522147"},
            "shippingOptions": [{}]}

    PAGE = ('<li><a href="https://www.ebay.com/itm/999?_from=R40">'
            '<span class="s-item__title"><span class="icon">i</span>'
            'Nvidia RTX 3090 24GB Founders</span>'
            '<span role="heading" class="s-item__price"><span>$500.00</span>'
            '</span></a></li>')

    def test_api_ext_id_is_numeric(self):
        from fp4sweep import ebay_api
        with mock.patch.object(ebay_api, "available", return_value=True), \
                mock.patch.object(ebay_api, "search",
                                  side_effect=lambda *a, **k: iter([dict(self.ITEM)])), \
                mock.patch.object(adapters, "get",
                                  side_effect=adapters.FetchError("walled")), \
                mock.patch("time.sleep"):
            cands = list(adapters.ebay())
        self.assertTrue(cands)
        self.assertEqual({c.ext_id for c in cands}, {"100833522147"})
        self.assertTrue(all(c.url.endswith("/itm/100833522147") for c in cands))

    def test_walled_ladder_probes_once_and_gives_up(self):
        # geo-walled eBay must not cost a full EBAY_TERMS walk per crawl:
        # one probe term, then skip (this saved ~8 min inside the 50 min
        # unit timeout, whose SIGTERM would skip verify AND export)
        from fp4sweep import ebay_api
        with mock.patch.object(ebay_api, "available", return_value=False), \
                mock.patch.object(adapters, "get",
                                  side_effect=adapters.FetchError("walled")) as g, \
                mock.patch("time.sleep"):
            cands = list(adapters.ebay())
        self.assertEqual(cands, [])
        self.assertEqual(g.call_count, 1)

    def test_unwalled_ladder_walks_every_term(self):
        # the probe only gates the SKIP; when search answers, all terms run
        from fp4sweep import ebay_api
        with mock.patch.object(ebay_api, "available", return_value=False), \
                mock.patch.object(adapters, "get",
                                  return_value=(self.PAGE, "direct")) as g, \
                mock.patch("time.sleep"):
            cands = list(adapters.ebay())
        self.assertEqual(g.call_count, len(adapters.EBAY_TERMS))
        self.assertEqual(cands[0].ext_id, "999")
        self.assertEqual(cands[0].price, 500.0)


class FamilyPatternTest(unittest.TestCase):
    """Named-family regexes are the one place a typo silently moves money;
    every entry pins both a steal and a miss that actually happened."""

    def setUp(self):
        self.cat = load_catalog()

    def filed(self, title):
        fam, _ = match_catalog(title, self.cat)
        return fam["id"] if fam else None

    def test_rtx3080_20_grabs_mods_not_storage(self):
        # the mis-grab: "\b" missing let "3080 ... 320GB SSD" file as 20GB
        for t in ("MSI GeForce RTX 3080 10GB 320GB SSD Bundle Gaming PC",
                  "Dell T710 Server 320 GB SSD 64GB RAM RTX 3080 10GB",
                  "Zotac RTX 3080 10GB 1TB SSD",
                  "RTX 3080 10GB + 500GB SSD",
                  "Gigabyte RTX 3080 10/12/20GB Gaming OC"):  # multi-SKU bait
            self.assertIsNone(self.filed(t), t)
        # real cards, including the "Desktop" marketing the first reject
        # words wrongly dropped
        for t in ("Nvidia RTX 3080 Turbo 20GB GDDR6X Dual Width Server GPU",
                  "RTX 3080 20GB Ampere for Qwen3-27B LLM Inference Desktop GPU",
                  "RTX 3080 Turbo 20gb Graphic Cards for Desktop Ai Deep Learning",
                  "RTX 3080 20GB GDDR6X 320bit for Workstaon Desktop"):
            self.assertEqual(self.filed(t), "rtx3080_20", t)

    def test_mi350_spellings(self):
        self.assertEqual(self.filed("AMD INSTINCT MI350P GPU 144GB"), "mi350p")
        self.assertEqual(self.filed("AMD MI350 PCIE 144GB HBM3e Accelerator"),
                         "mi350p")
        for t in ("AMD Instinct MI350X 288GB OAM tray",
                  "Xiaomi Smart 350 Pro blender"):
            self.assertNotEqual(self.filed(t), "mi350p", t)

    def test_arcb50_not_shadowed_by_b60(self):
        self.assertEqual(self.filed("GUNNIR Arc Pro B50 Low Profile 16GB"),
                         "arcb50")
        self.assertEqual(self.filed("Intel Arc Pro B60 24GB"), "arcb60")

    def test_ada_workstation_families(self):
        # added 2026-12-17 (rtx4500ada / rtxa4500 / rtx4000sffada): clean
        # titles land, lineup stuffing and Blackwell-PRO bait do not
        self.assertEqual(
            self.filed("NVIDIA RTX 4500 Ada Generation 24GB GDDR6"),
            "rtx4500ada")
        self.assertEqual(
            self.filed("NVIDIA RTX A4500 20GB GDDR6 Graphic Board"),
            "rtxa4500")
        self.assertEqual(
            self.filed("NVIDIA RTX 4000 SFF Ada 20GB Low Profile"),
            "rtx4000sffada")
        for t in ("Brand New Gaming Card 6GB 12GB 16G 20GB 24GB 48GB RTX "
                  "A2000 A4000 A4500 A5000 A5500 A6000 Graphics Card",
                  "For NVIDIA Blackwell RTX 2000 Ada 4500 Ada PRO2000 "
                  "PRO4000 PRO5000 GDDR7 With ECC",
                  "NVIDIA Quadro RTX 4000 SFF A6000 48GB Graphics Card",
                  "GPU RTX 4000 SFF A5500 A6000 wholesale"):
            for fam in ("rtx4500ada", "rtxa4500", "rtx4000sffada"):
                self.assertNotEqual(self.filed(t), fam, t)
        # the A4500 HAS NVLink: ready/pair titles are real stock; the bridge
        # accessory dies in ACCESSORY_RE, not in the family reject
        self.assertEqual(
            self.filed("NVIDIA RTX A4500 20GB GDDR6 NVLink Ready"),
            "rtxa4500")
        from fp4sweep.store import ACCESSORY_RE, gpu_count
        self.assertTrue(ACCESSORY_RE.search(
            "For NVLink Bridge 2-slot for RTX A4500/A6000 Graphics Card"))
        self.assertFalse(ACCESSORY_RE.search(
            "NVIDIA RTX A4500 20GB GDDR6 NVLink Ready Workstation Card"))
        # a pile listing with a bridge in the box is still a card pile
        self.assertFalse(ACCESSORY_RE.search(
            "2x NVIDIA GeForce RTX 3090 24GB Turbo Blower + NVLink Bridge"))
        # Japanese multi-card lots: 2枚セット is a pair, 1枚 stays a single
        self.assertEqual(gpu_count("2枚セット総計40GB VRAM NVIDIA RTX A4500"), 2)
        self.assertEqual(gpu_count("NVIDIA RTX A4500 1枚 動作確認済"), 1)

    def test_storage_sizes_are_not_vram(self):
        # "512GB SSD" is storage, not memory: the SSD negative-lookahead in
        # the size overrides must skip the B in "GB" too, or backtracking
        # over b? prices a Mac Studio at $5/GB on its SSD (2026-12-18)
        from fp4sweep.store import match_catalog
        for t, want in (("Apple Mac Studio M5 Max 36GB RAM 512GB SSD", 36),
                        ("Apple Mac Studio M5 Ultra 512GB RAM 8TB SSD", 512),
                        ("DGX Spark 64GB 1TB SSD", 64)):
            e, v = match_catalog(t, self.cat)
            self.assertEqual(v, want, t)

    def test_strixhalo_pro_spelling(self):
        # the HP Z2 Mini G1a spelling "AI Max+ PRO 395" is the same chip
        self.assertEqual(
            self.filed("HP Z2 Mini G1a Ryzen AI Max+ PRO 395 128GB RAM 1TB SSD"),
            "strixhalo")
        self.assertEqual(self.filed("Ryzen AI Max+ PRO 495 192GB"),
                         "gorgonhalo")


class SnipeLaneTest(unittest.TestCase):
    def test_ending_soon_bids_leave_the_board_and_enter_the_snipe_lane(self):
        # Waleed wants the auctions he can snipe, not a street price that a
        # closing bid will outrun: a pure auction inside the window leaves
        # every board surface and ships in its own export lane (2026-12-18)
        import tempfile
        from pathlib import Path
        from fp4sweep import run
        db = connect(":memory:")
        store = Store(db)
        now = time.time()
        soon = Candidate(source="yahoojp", ext_id="s1", url="u1",
                         title="NVIDIA Tesla P40 24GB GPU auction",
                         price=2000.0, currency="USD",
                         meta={"end": now + 6 * 3600, "bin": False,
                               "ship": "proxy"})
        later = Candidate(source="yahoojp", ext_id="s2", url="u2",
                          title="NVIDIA Tesla P40 24GB GPU auction",
                          price=5000.0, currency="USD",
                          meta={"end": now + 48 * 3600, "bin": False,
                                "ship": "proxy"})
        buy = Candidate(source="yahoojp", ext_id="s3", url="u3",
                        title="NVIDIA Tesla P40 24GB GPU buy now",
                        price=4000.0, currency="USD",
                        meta={"end": now + 6 * 3600, "bin": True,
                              "ship": "proxy"})
        dear = Candidate(source="yahoojp", ext_id="s4", url="u4",
                         title="NVIDIA Tesla P40 24GB GPU auction",
                         price=9000.0, currency="USD",
                         meta={"end": now + 6 * 3600, "bin": False,
                               "ship": "proxy"})
        for c in (soon, later, buy, dear):
            store.upsert(c, CATALOG)
            store.set_verdict(f"yahoojp:{c.ext_id}", True, 1, 24, "p40", "test")
        active_keys = {r["key"] for r in store.active()}
        self.assertNotIn("yahoojp:s1", active_keys)
        self.assertIn("yahoojp:s2", active_keys)
        self.assertIn("yahoojp:s3", active_keys)
        self.assertNotIn("yahoojp:s1", [r["key"] for r in store.news()])
        # the flag is about timing; the discount filter happens at export
        self.assertEqual(sorted(r["key"] for r in store.snipe_rows()),
                         ["yahoojp:s1", "yahoojp:s4"])
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(run, "EXPORT_PATH", Path(td) / "market.json"):
            run.export(db)
            payload = json.loads((Path(td) / "market.json").read_text())
        lanes = [s for s in payload["snipes"] if s["product"] == "Tesla P40"]
        self.assertEqual(len(lanes), 1)  # s4 ends soon but sits above street
        self.assertAlmostEqual(lanes[0]["left_h"], 6.0, delta=0.2)
        self.assertGreaterEqual(lanes[0]["disc_pct"], 25)


if __name__ == "__main__":
    unittest.main()
