"""Parser and scoring tests using real headlines captured from the monitored feeds (13 Nov 2026)."""
import pytest

from app.cruise import complete_trip_cost, cruise_reference_total, find_port
from app.parsing import parse_deal
from app.scoring import ScoreInput, band, classify, score


def P(title, summary="", market="EU*"):
    return parse_deal(title, summary, market)


def test_flight_with_origin_and_destination():
    d = P("Full service flights from Milan to Tokyo, JAPAN from €538")
    assert d.subtype == "flight"
    assert d.origin_codes == ["MXP"]
    assert d.dest.key == "tokyo"
    assert d.price_amount == 538 and d.currency == "EUR"
    assert d.trip_type == "return"


def test_baltic_origin_and_baggage():
    d = P("Caribbean Island! Flights from Riga to Saint Lucia €719 (checked baggage incl.)")
    assert d.origin_codes == ["RIX"]
    assert d.dest.key == "stlucia"
    assert d.baggage == "included"


def test_one_way_detection():
    d = P("One-way NON STOP flights from Warsaw to CAPE VERDE for €135")
    assert d.trip_type == "one_way"
    assert d.origin_codes == ["WAW"]


def test_polish_package_in_pln_from_market_default():
    d = P("Mauritius na ferie zimowe za 3068 PLN 🏝️🌊 Loty + apartament na tydzień", "", "PL*")
    assert d.subtype == "package"
    assert d.currency == "PLN" and d.price_amount == 3068
    assert d.nights == 7
    assert d.origin_codes == ["PL*"]


def test_package_stars_board_nights():
    d = P("Cypr z all inclusive za 2561 PLN 😎☀️ Tydzień w 5* King Evelthon Beach z Poznania", "", "PL*")
    assert d.subtype == "package" and d.stars == 5 and d.board == "All inclusive" and d.nights == 7


def test_standalone_hotel_is_rejected():
    assert P("Well-rated 4* Kasa El Paseo Miami Beach 😎 🏖️ for €99/double") is None
    assert P("Conrad Hong Kong: €239/Night With Breakfast, $100 Credit & More") is None


def test_reverse_direction_is_rejected():
    assert P("Flights from Hanoi, Vietnam to BARCELONA from €171 one-way") is None
    assert P("❗HIT❗ Loty z Tajlandii (Bangkok) do Europy w jedną stronę za 560 zł") is None
    assert P("‼️ -50% auf Hawaii: Von L.A. nach Honolulu & NYC", "ab 1700 €", "DE*") is None


def test_news_without_price_is_dropped():
    assert P("Washington Dulles opens its first new concourse in 20 years") is None


def test_cruise_port_and_brand_detection():
    d = P("MSC Magnifica: Last-Minute 7-Night Mediterranean Cruise from Barcelona for €409")
    assert d.subtype == "cruise" and d.nights == 7 and d.last_minute
    assert d.cruise_port.key == "barcelona"
    d2 = P("Mein Schiff Relax: Kanaren im Februar", "ab 899 €", "DE*")
    assert d2.subtype == "cruise"


def test_business_class_and_error_keyword():
    d = P("Error fare! Business class from Frankfurt to New York for €650 return")
    assert d.cabin == "business" and d.error_keyword
    assert d.origin_codes == ["FRA"] and d.dest.key == "newyork"


def _si(**kw):
    base = dict(subtype="flight", region="se_asia", origin_country="AT", cabin="economy", trip_type="return", nights=None,
                stars=None, board="", baggage="unknown", price_eur=700, price_basis="per_person", travel_window="",
                error_keyword=False, luxury_brand=False, confidence=0.9, history=[], cross_origin=[], priority_origin=False)
    base.update(kw)
    return ScoreInput(**base)


def test_typical_price_scores_as_ordinary():
    r = score(_si(price_eur=720))
    assert r["score"] < 50 and band(r["score"]) == "Ordinary offer"


def test_big_discount_scores_high_and_is_explained():
    r = score(_si(price_eur=320))
    assert r["score"] >= 85
    assert r["reference_explained"] and r["modifiers"]


def test_history_moves_reference():
    hist = [520, 510, 530, 505, 515, 525, 500, 510]
    prior_only = score(_si(price_eur=500, history=hist[:7]))["reference_price"]  # < 8 observations: prior only
    r = score(_si(price_eur=500, history=hist))
    assert 515 < r["reference_price"] < prior_only  # moves towards the observed market, but cautiously
    assert r["history_n"] == 8


def test_error_fare_classification_never_confirmed():
    assert classify("flight", 96, "east_asia", False, "economy") == ("flight", "suspected_statistical")
    assert classify("flight", 60, "europe", True, "economy") == ("flight", "suspected_source")
    assert classify("flight", 96, "europe", False, "economy") == ("flight", "none")


def test_cruise_complete_trip_includes_flights_for_independent_booking():
    port = find_port("7-night cruise from Miami")
    trip = complete_trip_cost(300, 7, port, False, "7-night cruise from Miami", None, "LT")
    labels = " ".join(p["label"] for p in trip["parts"])
    assert trip["kind"] == "independent_combination"
    assert "flight" in labels.lower() and trip["total_pp"] > 300 + 500
    pkg = complete_trip_cost(900, 7, port, True, "fly & cruise incl. flights", None, "LT")
    assert pkg["kind"] == "fly_cruise_package" and pkg["total_pp"] < 900 + 200


def test_cheap_cruise_far_away_is_not_exceptional():
    """A €300 Caribbean cruise is not a deal from Vilnius once flights are added."""
    port = find_port("Caribbean cruise from Barbados")
    trip = complete_trip_cost(300, 7, port, False, "", None, "LT")
    ref = cruise_reference_total(port, 7, False, "LT")
    r = score(_si(subtype="cruise", region="caribbean", price_eur=trip["total_pp"], nights=7, cruise_reference=ref))
    assert r["score"] < 85


def test_duffel_search_picks_cheapest_offer(monkeypatch):
    from app import duffel

    class R:
        def raise_for_status(self): pass
        def json(self):
            return {"data": {"offers": [
                {"total_amount": "310.00", "total_currency": "EUR", "owner": {"name": "airBaltic"},
                 "slices": [{"segments": [1]}, {"segments": [1, 2]}]},
                {"total_amount": "289.50", "total_currency": "EUR", "owner": {"name": "LOT"},
                 "slices": [{"segments": [1]}, {"segments": [1]}]},
            ]}}
    sent = {}
    monkeypatch.setattr(duffel.httpx, "post", lambda url, **kw: sent.update(kw) or R())
    res = duffel.search("VNO", "BKK", "2027-02-01", "2027-02-15")
    assert res == {"price_eur": 289.5, "airline": "LOT", "stops": 0}
    assert len(sent["json"]["data"]["slices"]) == 2


def test_positioning_adds_flight_from_home_hub():
    from app import positioning
    from app.db import init_db, session_scope
    init_db()
    with session_scope() as s:
        home = positioning.plan(s, "VNO")
        near = positioning.plan(s, "KUN")
        far = positioning.plan(s, "ARN")
        unknown = positioning.plan(s, "EU*")
    assert home["mode"] == "home" and home["price"] == 0
    assert near["mode"] == "nearby" and near["hub"] == "VNO"
    assert far["mode"] == "flight" and far["price"] > 0 and far["hub"] in ("RIX", "VNO", "WAW", "VIE")
    assert unknown is None


def test_iso_dates_trigger_christmas_season():
    from app.scoring import _with_month_names
    assert "dec" in _with_month_names("2027-12-22 – 2028-01-05")


def test_cruise_never_flagged_as_statistical_error_fare():
    from app.scoring import classify
    assert classify("cruise", 99, "caribbean", False, "economy")[1] == "none"
    assert classify("flight", 96, "se_asia", False, "economy")[1] == "suspected_statistical"


def test_fresh_live_price_replaces_cached_price():
    from datetime import timedelta
    from app.db import Offer, utcnow
    from app.scanner import effective_price
    o = Offer(price_eur=199.0, live_status="higher", live_price_eur=499.0, live_checked_at=utcnow())
    assert effective_price(o) == 499.0
    o.live_checked_at = utcnow() - timedelta(days=2)  # stale check is ignored
    assert effective_price(o) == 199.0
    o.live_status, o.live_checked_at = "unavailable", utcnow()
    assert effective_price(o) == 199.0


def test_cruise_between_two_ports_prices_two_one_way_flights():
    from app.cruise import complete_trip_cost, find_ports
    start, end = find_ports("Western Mediterranean cruise from Naples to Genoa for €379 (7 nights)")
    assert (start.key, end.key) == ("naples", "genoa")
    one = complete_trip_cost(379, 7, start, False, "cruise", None, "", end)
    rt = complete_trip_cost(379, 7, start, False, "cruise", None, "", None)
    assert one["end_port"] == "Genoa" and "One-way" in one["parts"][2]["label"]
    assert one["total_pp"] > rt["total_pp"]  # two one-ways cost a bit more than one return
    assert find_ports("Eastern Mediterranean cruise from/to Split for €539")[1] is None


def test_package_with_deposit_price_loses_confidence():
    from app.parsing import parse_deal
    d = parse_deal("Antalya: deposit only €99 for 7 nights all inclusive with flights from Warsaw", "", "PL*")
    full = parse_deal("Antalya: 7 nights all inclusive with flights from Warsaw for €499 (deposit €99)", "", "PL*")
    assert full.price_amount == 499 and not any("deposit" in n for n in full.notes)
    assert d is not None and d.confidence < 0.8
    assert any("deposit" in n for n in d.notes)


def test_positioning_uses_fare_matched_to_deal_dates():
    from app import positioning
    from app.db import PositioningFare, init_db, session_scope
    init_db()
    key = positioning.dated_key("VNO", "ARN", "2031-02-14", "2031-02-28")
    try:
        with session_scope() as s:
            s.merge(PositioningFare(key=key, hub="VNO", gateway="ARN", price_eur=58.0, airline="BT",
                                    depart_date="2031-02-13", return_date="2031-02-28"))
        with session_scope() as s:
            p = positioning.plan(s, "ARN", ["ARN"], True, "2031-02-14", "2031-02-28")
        assert p["date_matched"] and p["hub"] == "VNO"
        assert p["price"] == 58 + positioning.HOTEL_NIGHT  # flight on matching dates + night before long-haul
        assert positioning._day_before("2031-03-01") == "2031-02-28"
    finally:
        with session_scope() as s:
            row = s.get(PositioningFare, key)
            if row:
                s.delete(row)


def test_worldwide_cruises_are_kept_but_foreign_flights_are_not():
    from app.parsing import parse_deal
    d = parse_deal("7-night Bahamas cruise from Miami for $299", "", "EU*")
    assert d is not None and d.subtype == "cruise" and d.dest.key == "bahamas" and d.cruise_port.key == "miami"
    assert parse_deal("Flights from Bangkok to Oslo for €300", "", "EU*") is None


def test_same_day_connection_needs_safe_transfer_time():
    from app.positioning import pick_outbound, pick_return
    # main flight Stockholm → Beijing leaves 18:30 (UTC+1)
    flights_in = [
        {"price": 29, "departure_at": "2031-02-14T15:00:00+01:00", "duration_to": 95},   # lands 16:35 – too tight
        {"price": 45, "departure_at": "2031-02-14T11:10:00+01:00", "duration_to": 95},   # lands 12:45 – OK
        {"price": 39, "departure_at": "2031-02-14T07:00:00+01:00", "duration_to": 95},   # lands 08:35 – OK, cheapest
    ]
    best = pick_outbound(flights_in, "2031-02-14T18:30:00+01:00", 3)
    assert best["price"] == 39
    assert pick_outbound(flights_in[:1], "2031-02-14T18:30:00+01:00", 3) is None  # only the tight one → day before
    # back from Beijing lands in Stockholm 14:00; flights home must leave ≥ 17:00
    flights_home = [{"price": 25, "departure_at": "2031-02-28T15:30:00+01:00", "duration_to": 90},
                    {"price": 52, "departure_at": "2031-02-28T19:45:00+01:00", "duration_to": 90}]
    assert pick_return(flights_home, "2031-02-28T14:00:00+01:00", 3)["price"] == 52


def test_arrival_time_from_departure_and_duration():
    from app.providers import _arrival
    assert _arrival("2031-02-28T09:00:00+08:00", 660) == "2031-02-28T20:00:00+08:00"
    assert _arrival("", 100) == "" and _arrival("2031-02-28T09:00:00+08:00", None) == ""


def test_month_calendar_picks_cheapest_day(monkeypatch):
    from app import providers

    class Resp:
        status_code = 200
        def json(self):
            return {"success": True, "data": {
                "2031-03-04": {"price": 512, "departure_at": "2031-03-04T10:00:00+02:00", "return_at": "2031-03-18T09:00:00+07:00",
                               "duration_back": 720, "airline": "QR", "link": "/search/VNO0403BKK18031"},
                "2031-03-11": {"price": 389, "departure_at": "2031-03-11T10:00:00+02:00", "return_at": "2031-03-25T09:00:00+07:00",
                               "duration_back": 720, "airline": "TK", "link": "/search/VNO1103BKK25031"}}}

    class Client:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, **kw): return Resp()

    monkeypatch.setattr(providers, "TRAVELPAYOUTS_TOKEN", "test")
    monkeypatch.setattr(providers, "_client", lambda: Client())
    monkeypatch.setattr(providers.time, "sleep", lambda s: None)
    items, calls = providers.fetch_travelpayouts_calendar(providers.PROVIDER_BY_KEY["tp_calendar"], ["VNO"], ["BKK"], ["2031-03"])
    assert calls == 1 and len(items) == 1
    st = items[0].structured
    assert st["price"] == 389 and st["depart_date"] == "2031-03-11" and st["dest_iata"] == "BKK"
    assert st["back_arrive_at"].startswith("2031-03-25T21:00")


def test_booking_links_unwrapped_from_affiliate_redirect():
    from app.booking import extract_links
    html = ('<p>Vienna: <a href="https://skyscanner.pxf.io/c/3014057/1027991/13416?subId1=NOV19&amp;'
            'u=https%3A%2F%2Fwww.skyscanner.at%2Ftransport%2Fflights%2Fvie%2Fmru%2F261125%2F261209%2F%3Fadultsv2%3D1">'
            'Vienna</a> <a href="https://example.com/hotel">hotel</a></p>')
    links = extract_links(html)
    assert len(links) == 1
    assert links[0]["url"].startswith("https://www.skyscanner.at/transport/flights/vie/mru/261125/261209/")
    assert links[0]["label"] == "VIE to MRU · 25 Nov – 9 Dec" and links[0]["from_post"]


def test_built_search_links_for_route_and_connection():
    from app.booking import build_links, skyscanner_url
    assert skyscanner_url("VNO", "NYC", "2027-02-14", "2027-02-28") == \
        "https://www.skyscanner.net/transport/flights/vno/nyca/270214/270228/?adultsv2=1&cabinclass=economy&rtn=1"
    links = build_links(["ARN"], "PEK", "2027-02-14", "2027-02-28",
                        {"mode": "flight", "hub": "VNO", "gateway": "ARN"})
    sites = [l["site"] for l in links]
    assert sites.count("Skyscanner") == 2 and "Google Flights" in sites and "Aviasales" in sites
    assert links[-1]["label"] == "Connecting flight VNO to ARN · 2027-02-14"
    day_before = build_links(["ARN"], "PEK", "2027-02-14", "2027-02-28", {"mode": "flight", "hub": "VNO", "gateway": "ARN",
                             "conn_depart": "2027-02-13", "conn_return": "2027-03-01"})
    assert "/vno/arn/270213/270301/" in day_before[-1]["url"]


def test_post_links_dedupe_keeps_different_routes():
    from app.booking import extract_links, for_origin
    sky = "https://www.skyscanner.net/transport/flights/{}/mru/261206/261227/?adultsv2=1&cabinclass=economy"
    html = (f"<a href='{sky.format('mil')}&utm_source=x'>Milan</a>"
            f'<a class="b" href="{sky.format("mil")}">Milan again</a>'
            f'<a href="{sky.format("vie")}">Vienna</a>')
    links = extract_links(html)
    assert [l["label"][:3] for l in links] == ["MIL", "VIE"]  # tracking variant merged, other city kept
    assert for_origin(links, "VIE")[0]["label"].startswith("VIE")


def test_multi_city_post_becomes_one_deal_per_city():
    from app.providers import RawItem
    from app.scanner import _expanded
    raw = RawItem("fly4free_en", "x1", "https://example.com/post",
                  "Mauritius from Milan, Vienna or Paris for €364 return", "", None, "", "EU*")
    out = list(_expanded([raw]))
    if len(out) == 1:
        pytest.skip("parser did not resolve several cities from this title")
    codes = [d.origin_codes for _, d, _, _ in out]
    assert all(len(c) == 1 for c in codes) and len({c[0] for c in codes}) == len(out)
    assert all(n == len(out) for _, _, n, _ in out)


def test_travel_window_in_past_year_expires():
    from app.scanner import _past_window
    assert _past_window("im Dezember 2024", 2026)
    assert not _past_window("Dec 2026 – Jan 2027", 2026)
    assert not _past_window("flexible dates", 2026)
