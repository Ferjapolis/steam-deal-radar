from __future__ import annotations

from datetime import date

from rich.console import Console

from deal_radar import cli
from deal_radar.db import Store
from deal_radar.models import OwnedGame
from deal_radar.purchases import classify, hours_per_money, parse_amount, parse_date, parse_history, summarize

# Estructura de la página «Historial de compras» (datos inventados).
PAGE = """
<table class="wallet_history_table"><tbody>
<tr class="wallet_table_row"><td class="wht_date">17 dic. 2025</td>
  <td class="wht_items">Portal 2<br>Left 4 Dead 2<div class="wth_payment">Visa</div></td>
  <td class="wht_type ">Compra <div class="wth_payment">Visa **10</div></td><td class="wht_total">ARS$ 12.345,67</td>
  <td class="wht_change wallet_column"><span class="wht_wallet_change"></span></td></tr>
<tr class="wallet_table_row"><td class="wht_date">20 dic. 2025</td>
  <td class="wht_items">Portal 2</td><td class="wht_type wht_refunded">Reembolso</td>
  <td class="wht_total">ARS$ 6.000,00</td><td class="wht_change"></td></tr>
<tr class="wallet_table_row"><td class="wht_date">3 ene. 2026</td>
  <td class="wht_items">Hades</td>
  <td class="wht_type ">Compra
      Cartera</td><td class="wht_total">ARS$ 3.000,00</td><td class="wht_change"></td></tr>
<tr class="wallet_table_row"><td class="wht_date">5 ene. 2026</td>
  <td class="wht_items">$20.00 USD de crédito de la Cartera comprados</td>
  <td class="wht_type ">Compra Clave de producto</td><td class="wht_total">$20.00 USD</td><td class="wht_change"></td></tr>
<tr class="wallet_table_row"><td class="wht_date">6 ene. 2026</td>
  <td class="wht_items">Skin de regalo</td>
  <td class="wht_type ">Compra como regalo Visa **10</td><td class="wht_total">ARS$ 500,00</td><td class="wht_change"></td></tr>
<tr class="wallet_table_row"><td class="wht_date">fecha rara</td>
  <td class="wht_items">Misterio</td><td class="wht_type ">Compra</td><td class="wht_total">ARS$ 1,00</td><td></td></tr>
</tbody></table>
"""


def test_parse_amount_handles_both_locales():
    assert parse_amount("ARS$ 12.345,67") == ("ARS", 12345.67)
    assert parse_amount("$12.34 USD") == ("USD", 12.34)
    assert parse_amount("US$ 5,00") == ("USD", 5.0)
    assert parse_amount("ARS$ 3.000") == ("ARS", 3000.0)  # un punto + 3 dígitos = miles
    assert parse_amount("-US$ 1,234.50") == ("USD", -1234.5)
    assert parse_amount("Gratis") == (None, None)


def test_parse_date_spanish_and_english():
    assert parse_date("17 dic. 2025") == date(2025, 12, 17)
    assert parse_date("17 Dec, 2025") == date(2025, 12, 17)
    assert parse_date("Dec 17, 2025") == date(2025, 12, 17)
    assert parse_date("17 ene 2026") == date(2026, 1, 17)
    assert parse_date("nada") is None


def test_classify_types():
    assert classify("Reembolso") == "refund" and classify("Refund") == "refund"
    assert classify("Compra") == "purchase" and classify("Purchase") == "purchase"
    assert classify("Compra como regalo Visa **10") == "gift"
    assert classify("Compra en un juego Cartera") == "ingame"  # «Cartera» no lo vuelve fondeo
    assert classify("Compra Clave de producto", ("$5.00 USD de crédito de la Cartera comprados",)) == "wallet"
    assert classify("Conversión Cartera") == "wallet"
    assert classify("Otra cosa") == "other"


def test_parse_history_rows():
    rows = parse_history(PAGE)
    assert len(rows) == 6
    first = rows[0]
    assert first.day == date(2025, 12, 17) and first.kind == "purchase"
    assert first.items == ("Portal 2", "Left 4 Dead 2") and first.payment == "Visa"
    assert (first.currency, first.total) == ("ARS", 12345.67)
    assert rows[1].kind == "refund" and rows[2].kind == "purchase" and rows[2].payment == "Cartera"  # pagado con saldo
    assert rows[3].kind == "wallet" and rows[3].raw_type == "Compra"  # canje de crédito: no es un juego
    assert rows[4].kind == "gift" and rows[5].day is None


def test_parse_history_ignores_other_pages():
    assert parse_history("<html><body><table><tr><td>nada</td></tr></table></body></html>") == []


def test_summary_nets_refunds_and_splits_by_game():
    s = summarize(parse_history(PAGE))
    ars = s.by_currency["ARS"]
    assert ars.spent == 15845.67 and ars.refunded == 6000.0 and ars.gifts == 500.0
    assert s.by_currency["USD"].topups == 20.0 and s.by_currency["USD"].spent == 0  # el crédito no es gasto
    assert round(ars.by_month["2025-12"], 2) == 6345.67 and ars.by_month["2026-01"] == 3500.0
    assert "Skin de regalo" not in ars.by_game  # lo regalado no cuenta como lo que pagaste por tus juegos
    # el pedido de dos juegos se reparte en partes iguales; el reembolso resta de Portal 2
    assert round(ars.by_game["Portal 2"], 2) == round(12345.67 / 2 - 6000.0, 2)
    assert ars.by_game["Hades"] == 3000.0
    assert len(s.refunds) == 1 and len(s.unrecognized) == 1  # la fila sin fecha se avisa
    assert s.first == date(2025, 12, 17) and s.last == date(2026, 1, 6)


def test_hours_per_money_matches_titles_loosely():
    ars = summarize(parse_history(PAGE)).by_currency["ARS"]
    rows = hours_per_money(ars, {"Hades": 120, "Portal™ 2": 600, "Otro": 5})
    names = {r[0]: r for r in rows}
    assert names["Hades"][2] == 2.0 and names["Hades"][3] == 1500.0  # 3000 / 2 h
    assert "Portal 2" in names  # coincide aunque la biblioteca diga «Portal™ 2»
    assert hours_per_money(ars, {"Hades": 0})[0][3] is None  # pagado y sin jugar


def test_purchases_command(tmp_path, monkeypatch, capsys):
    page = tmp_path / "historial.html"
    page.write_text(PAGE, encoding="utf-8")
    db = tmp_path / "radar.duckdb"
    store = Store(db)
    store.sync_members([("1", "Fer")])
    store.replace_member_library("1", [OwnedGame(1, "Hades", 120)])
    store.close()
    (tmp_path / "family.toml").write_text('[[member]]\nname = "Fer"\nsteamid = "76561190000000001"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(f"DB_PATH={db}\nFAMILY_PATH={tmp_path / 'family.toml'}\n")
    for key in ("DB_PATH", "FAMILY_PATH", "STEAM_ID64"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cli, "console", Console(width=200, force_terminal=False))
    csv_path = tmp_path / "out.csv"
    assert cli.main(["--env", str(env), "purchases", str(page), "--csv", str(csv_path)]) == 0
    out = capsys.readouterr().out
    assert "6 transacciones" in out and "ARS" in out and "reembolso" in out
    assert csv_path.exists() and "Portal 2 | Left 4 Dead 2" in csv_path.read_text(encoding="utf-8-sig")

    (tmp_path / "vacio.html").write_text("<html></html>", encoding="utf-8")
    assert cli.main(["--env", str(env), "purchases", str(tmp_path / "vacio.html")]) == 1
    assert cli.main(["--env", str(env), "purchases", str(tmp_path / "no-existe.html")]) == 1


# --- historial transcripto a JSON ------------------------------------------------------------------

import json

import pytest

from deal_radar.purchases import load_json, read_history

JSON_DOC = {
    "member": "Feli",
    "transactions": [
        {"date": "2026-12-16", "kind": "ingame", "type": "Compra en un juego", "items": ["CS2 capsula"], "total": 3.96, "currency": "USD", "payment": "cartera", "wallet_change": -3.96},
        {"date": "2026-12-11", "kind": "refund", "items": ["Sifu"], "total": 4.74, "currency": "USD", "wallet_change": 4.74},
        {"date": "2025-02-15", "kind": "ingame", "items": ["Capsula"], "total": 0.25, "currency": "USD"},
        {"date": "2025-02-15", "kind": "ingame", "items": ["Capsula"], "total": 0.25, "currency": "USD"},  # mismo monto, mismo día
        {"date": "2025-02-21", "kind": "wallet", "items": ["$20.00 USD de crédito de la Cartera comprados"], "total": 20.0, "currency": "USD"},
        {"date": "2022-05-27", "kind": "purchase", "items": ["Mortal Kombat 11"], "total": 1199.0, "currency": "ARS"},
    ],
}


def test_load_json_keeps_every_row_and_nets_refunds():
    rows, member = load_json(json.dumps(JSON_DOC))
    assert member == "Feli" and len(rows) == 6  # las repetidas no se descartan: son compras reales
    s = summarize(rows)
    usd = s.by_currency["USD"]
    assert round(usd.spent, 2) == 4.46 and usd.refunded == 4.74 and usd.topups == 20.0
    assert s.by_currency["ARS"].spent == 1199.0
    assert rows[1].kind == "refund" and rows[1].wallet_change == 4.74


def test_load_json_rejects_bad_rows_with_the_row_number():
    for bad, message in [
        ({"transactions": [{"date": "16/12/2026", "kind": "purchase"}]}, "transacción 1: «date»"),
        ({"transactions": [{"date": "2026-12-16", "kind": "compra"}]}, "«kind»"),
        ({"transactions": [{"date": "2026-12-16", "kind": "purchase", "total": "3,96"}]}, "«total»"),
        ({"nada": []}, "transactions"),
    ]:
        with pytest.raises(ValueError, match=message):
            load_json(json.dumps(bad))
    with pytest.raises(ValueError, match="no es válido"):
        load_json("{")


def test_read_history_picks_the_format_by_extension(tmp_path):
    (tmp_path / "f.json").write_text(json.dumps(JSON_DOC), encoding="utf-8")
    (tmp_path / "h.html").write_text(PAGE, encoding="utf-8")
    assert read_history(tmp_path / "f.json")[1] == "Feli" and len(read_history(tmp_path / "f.json")[0]) == 6
    assert read_history(tmp_path / "h.html")[1] is None and len(read_history(tmp_path / "h.html")[0]) == 6
