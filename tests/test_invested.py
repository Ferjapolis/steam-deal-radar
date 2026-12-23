from __future__ import annotations

from datetime import date, timedelta

from rich.console import Console

from deal_radar import cli
from deal_radar.db import Store
from deal_radar.invested import build_investment, render_page
from deal_radar.models import OwnedGame, PricePoint
from deal_radar.purchases import Transaction, parse_history

from test_purchases import PAGE

SERIES = {date(2025, 12, 1) + timedelta(days=i): 1000.0 for i in range(60)}  # US$1 = $1000 todos los días


def tx(day, kind, total, currency="USD", items=("Juego",)):
    return Transaction(day, "", items, kind, kind, total, currency)


def build(transactions, **kw):
    args = dict(
        transactions=transactions, series=SERIES, rate_now=1200.0,
        libraries={"1": {10: ("A", 60), 20: ("B", 0)}, "2": {20: ("B", 0), 30: ("C", 0)}},
        members={"1": "Fer", "2": "Ana"}, prices={10: 10.0, 20: 20.0, 30: 30.0},
        details={10: {"categories": ["Un jugador", "Préstamo familiar"]}, 20: {"categories": ["Préstamo familiar"]},
                 30: {"categories": ["Un jugador"]}},
        me="fer", fx_label="Dólar MEP", today=date(2026, 1, 20),
    )
    args.update(kw)
    return build_investment(**args)


def test_totals_convert_both_ways_and_skip_what_is_not_spending():
    d = build([
        tx(date(2025, 12, 10), "purchase", 10.0),                      # US$10 -> $10.000
        tx(date(2025, 12, 12), "gift", 5.0, items=("Regalo",)),        # US$5 -> $5.000
        tx(date(2025, 12, 20), "refund", 4.0),                         # reembolso: resta
        tx(date(2025, 12, 21), "purchase", 3000.0, currency="ARS"),    # $3.000 = US$3
        tx(date(2025, 12, 22), "wallet", 20.0),                        # fondeo: no cuenta
        tx(date(2025, 12, 23), "purchase", 9.0, currency="EUR"),       # otra moneda: se avisa
    ])
    t = d["totals"]
    assert (t["usd_spent"], t["usd_refunded"], t["usd_net"]) == (18.0, 4.0, 14.0)
    assert (t["ars_spent"], t["ars_refunded"], t["ars_net"]) == (18000.0, 4000.0, 14000)
    assert t["usd_gifts"] == 5.0 and d["skipped"] == 1
    assert d["monthly"] == [{"month": "2025-12", "usd": 14.0, "ars": 14000}]
    assert [r["kind"] for r in d["rows"]] == ["purchase", "refund", "gift", "purchase"]  # lo nuevo primero
    assert d["rows"][1]["usd"] == -4.0


def test_purchase_without_rate_for_its_date_is_not_counted():
    d = build([tx(date(2020, 1, 1), "purchase", 10.0)])
    assert d["skipped"] == 1 and d["totals"]["usd_net"] == 0 and d["rows"] == []


def test_library_value_family_loans_and_duplicates():
    d = build([tx(date(2025, 12, 10), "purchase", 10.0)])
    lib = d["library"]
    me = lib["me"]
    assert me["name"] == "Fer" and me["value_usd"] == 30.0 and me["value_ars"] == 36000
    assert (me["lent_games"], me["lent_usd"]) == (1, 10.0)  # A: Préstamo familiar y nadie más lo tiene; B lo tiene Ana
    assert me["duplicated_usd"] == 20.0  # B está en las dos bibliotecas
    assert lib["family_usd"] == 60.0 and lib["family_games"] == 3  # A + B + C, sin contar B dos veces
    assert lib["ratio"] == 3.0  # 30 de biblioteca / 10 invertidos


def test_without_pesos_rate_values_stay_in_dollars():
    d = build([tx(date(2025, 12, 10), "purchase", 10.0)], rate_now=None)
    assert d["library"]["me"]["value_ars"] is None and d["library"]["family_ars"] is None


def test_page_embeds_data_without_payment_details_and_survives_script_closing():
    rows = parse_history(PAGE)
    d = build(rows + [tx(date(2025, 12, 10), "purchase", 1.0, items=("</script><b>x",))])
    page = render_page(d)
    assert "Visa" not in page and "**10" not in page  # el medio de pago no viaja a la página
    assert "</script><b>x" not in page and "<\\/script>" in page  # no se puede cerrar el <script> desde un título
    assert page.count("</script>") == 1


def test_invested_command_writes_page(tmp_path, monkeypatch):
    page = tmp_path / "historial.html"
    page.write_text(PAGE, encoding="utf-8")
    db = tmp_path / "radar.duckdb"
    store = Store(db)
    store.sync_members([("76561190000000001", "Fer")])
    store.replace_member_library("76561190000000001", [OwnedGame(10, "Hades", 120)])
    store.insert_history("steam:10", [PricePoint(ts=__import__("datetime").datetime(2025, 12, 1), price=5.0, regular=20.0, cut=75)])
    store.close()
    (tmp_path / "family.toml").write_text('[[member]]\nname = "Fer"\nsteamid = "76561190000000001"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(f"DB_PATH={db}\nFAMILY_PATH={tmp_path / 'family.toml'}\n")
    for key in ("DB_PATH", "FAMILY_PATH", "STEAM_ID64"):
        monkeypatch.delenv(key, raising=False)
    series = {date(2025, 12, 1) + timedelta(days=i): 1000.0 for i in range(120)}
    monkeypatch.setattr(cli, "load_history", lambda *a, **k: series)
    monkeypatch.setattr(cli, "get_rates", lambda *a, **k: ({"bolsa": {"sell": 1500.0}}, None))
    monkeypatch.setattr(cli, "console", Console(width=200, force_terminal=False))
    out = tmp_path / "out" / "inversion.html"
    assert cli.main(["--env", str(env), "invested", str(page), "--out", str(out), "--no-open"]) == 0
    text = out.read_text(encoding="utf-8")
    assert '"rate_now": 1500.0' in text and '"value_usd": 20.0' in text
    (tmp_path / "vacio.html").write_text("<html></html>", encoding="utf-8")
    assert cli.main(["--env", str(env), "invested", str(tmp_path / "vacio.html"), "--out", str(out), "--no-open"]) == 1
