from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from openpyxl import Workbook
from rich.console import Console

from deal_radar.config import Settings
from deal_radar import cli
from deal_radar.db import Store
from deal_radar.purchases import Transaction, payment_kind, read_history
from deal_radar.purchases_import import from_xlsx, purchases_dir, to_doc, write_doc

from test_purchases import PAGE

FER, ANA = "76561190000000001", "76561190000000002"


def make_xlsx(path):
    """Planilla con el mismo diseño que la del historial pegado desde Steam (títulos combinados en dos renglones)."""
    wb = Workbook()
    ws = wb.active
    ws.append([])
    ws.append(["Fecha", "Artículos", "Tipo", "Precio", "Impuestos", "Envío", "Total", "Cartera"])
    ws.append([None, None, None, None, None, None, None, "Cambio", "Saldo"])
    ws.merge_cells("H2:I2")
    rows = [
        (datetime(2026, 12, 16), "Counter-Strike 2\nCápsula", "Compra en un juego\nCartera", None, "$3.96 USD", "-$3.96 USD", "$0.78 USD"),
        (datetime(2026, 12, 11), "Sifu\nReembolso", "Reembolso\n$3.16 USD Cartera\n$1.58 USD Mastercard", None, "$4.74 USD", "=$4.74 USD", "$4.74 USD"),
        (datetime(2026, 12, 9), "BioShock", "Compra\nMastercard **21", "-80%\n$19.99 USD $4.00 USD", "$4.00 USD", None, None),
        (datetime(2026, 11, 27), "Pack A\n\nRegalo enviado a thiagoo\n\nPack B", "Compra como regalo\nMastercard **21", None, "$2.00 USD", None, None),
        (datetime(2026, 11, 12), "Mercado de la comunidad de Steam", "7 transacciones del Mercado\nCartera", None, "$3.16 USD\nCrédito", "=+$3.16 USD", "$3.16 USD"),
        (datetime(2025, 2, 15), "Capsula", "Compra en un juego\nCartera", None, "$0.25 USD", "-$0.25 USD", None),
        (datetime(2025, 2, 15), "Capsula", "Compra en un juego\nCartera", None, "$0.25 USD", "-$0.25 USD", None),  # repetida: es otra compra
        (datetime(2022, 5, 27), "Mortal Kombat 11", "Compra\nVisa **27", "ARS$ 1.199,00", "ARS$ 1.199,00", None, None),
    ]
    for d, items, kind, price, total, change, balance in rows:
        ws.append([d, items, kind, price, None, None, total, change, balance])
    wb.save(path)


def test_from_xlsx_reads_the_steam_layout(tmp_path):
    make_xlsx(tmp_path / "h.xlsx")
    rows = from_xlsx(tmp_path / "h.xlsx")
    assert [r.kind for r in rows] == ["ingame", "refund", "purchase", "gift", "market", "ingame", "ingame", "purchase"]
    sifu = rows[1]
    assert sifu.items == ("Sifu",) and sifu.total == 4.74 and sifu.payment == "mixto"
    assert sifu.wallet_change == 4.74  # «=$4.74 USD»: el «+» que se comió la planilla
    assert rows[4].wallet_change == 3.16 and rows[0].wallet_change == -3.96
    assert (rows[2].list_price, rows[2].discount_pct, rows[2].total) == (19.99, 80, 4.0)
    assert rows[3].items == ("Pack A", "Pack B") and rows[3].kind == "gift"  # sin «Regalo enviado a …»
    assert (rows[7].currency, rows[7].total, rows[7].day) == ("ARS", 1199.0, date(2022, 5, 27))
    assert len(rows) == 8 and rows[5].items == rows[6].items  # las repetidas se conservan


def test_from_xlsx_complains_about_a_sheet_without_headers(tmp_path):
    wb = Workbook()
    wb.active.append(["hola", "mundo"])
    wb.save(tmp_path / "x.xlsx")
    with pytest.raises(ValueError, match="títulos"):
        from_xlsx(tmp_path / "x.xlsx")


def test_payment_kind_never_keeps_card_digits():
    assert payment_kind("Visa **10") == "tarjeta" and payment_kind("Mastercard **21") == "tarjeta"
    assert payment_kind("$3.16 USD Cartera $1.58 USD Mastercard") == "mixto"
    assert payment_kind("Cartera") == "cartera" and payment_kind("Clave de producto") == "clave"
    assert payment_kind("Regalo enviado a alguien") is None and payment_kind(None) is None
    for kind in ("cartera", "tarjeta", "mixto", "clave"):
        assert payment_kind(kind) == kind  # volver a limpiar no lo pierde


def setup(tmp_path, monkeypatch):
    db = tmp_path / "radar.duckdb"
    (tmp_path / "family.toml").write_text(
        f'[[member]]\nname = "Fer"\nsteamid = "{FER}"\n[[member]]\nname = "Ana"\nsteamid = "{ANA}"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(f"DB_PATH={db}\nFAMILY_PATH={tmp_path / 'family.toml'}\n")
    for key in ("DB_PATH", "FAMILY_PATH", "STEAM_ID64"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cli, "console", Console(width=200, force_terminal=False))
    return env, db


def test_import_html_and_xlsx_write_one_json_per_steamid(tmp_path, monkeypatch):
    env, db = setup(tmp_path, monkeypatch)
    (tmp_path / "h.html").write_text(PAGE, encoding="utf-8")
    make_xlsx(tmp_path / "h.xlsx")
    assert cli.main(["--env", str(env), "import-purchases", str(tmp_path / "h.html"), "--member", "Fer"]) == 0
    assert cli.main(["--env", str(env), "import-purchases", str(tmp_path / "h.xlsx"), "--member", "ana"]) == 0
    out = purchases_dir(db)
    assert sorted(p.name for p in out.glob("*.json")) == [f"{FER}.json", f"{ANA}.json"]
    for steamid in (FER, ANA):
        text = (out / f"{steamid}.json").read_text(encoding="utf-8")
        assert json.loads(text)["steamid"] == steamid
        assert "Visa" not in text and "Mastercard" not in text and "**" not in text and "thiagoo" not in text
    fer = json.loads((out / f"{FER}.json").read_text(encoding="utf-8"))["transactions"]
    assert fer[0]["payment"] == "tarjeta" and fer[2]["payment"] == "cartera" and len(fer) == 6


def test_import_needs_a_known_member_and_protects_against_partial_exports(tmp_path, monkeypatch):
    env, db = setup(tmp_path, monkeypatch)
    (tmp_path / "h.html").write_text(PAGE, encoding="utf-8")
    assert cli.main(["--env", str(env), "import-purchases", str(tmp_path / "h.html")]) == 1  # hay dos integrantes
    assert cli.main(["--env", str(env), "import-purchases", str(tmp_path / "h.html"), "--member", "Zoe"]) == 1
    assert cli.main(["--env", str(env), "import-purchases", str(tmp_path / "nada.html"), "--member", "Fer"]) == 1
    assert cli.main(["--env", str(env), "import-purchases", str(tmp_path / "h.html"), "--member", "Fer"]) == 0
    short = tmp_path / "corto.html"
    short.write_text(PAGE.split('<tr class="wallet_table_row"><td class="wht_date">3 ene. 2026')[0] + "</tbody></table>", encoding="utf-8")
    assert cli.main(["--env", str(env), "import-purchases", str(short), "--member", "Fer"]) == 1  # menos que lo guardado
    assert len(json.loads((purchases_dir(db) / f"{FER}.json").read_text(encoding="utf-8"))["transactions"]) == 6
    assert cli.main(["--env", str(env), "import-purchases", str(short), "--member", "Fer", "--force"]) == 0
    assert (purchases_dir(db) / f"{FER}.json.bak").exists()  # lo anterior queda de respaldo


def test_store_keeps_every_row_and_replaces_per_member(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    t = lambda day, total: Transaction(day, day.isoformat(), ("Capsula",), "ingame", "Compra en un juego", total, "USD", "cartera", -total, 19.99, 80)  # noqa: E731
    store.replace_purchases(FER, [t(date(2025, 2, 15), 0.25), t(date(2025, 2, 15), 0.25)])
    store.replace_purchases(ANA, [t(date(2025, 3, 1), 1.0)])
    got = store.purchases(FER)
    assert len(got) == 2 and got[0] == got[1] and got[0].list_price == 19.99 and got[0].wallet_change == -0.25
    store.replace_purchases(FER, [t(date(2025, 2, 16), 0.5)])  # el archivo nuevo reemplaza entero
    assert [x.total for x in store.purchases(FER)] == [0.5] and len(store.purchases(ANA)) == 1
    store.sync_members([(FER, "Fer")])  # Ana ya no es integrante: se va con sus datos
    assert store.purchases(ANA) == []
    store.close()


def test_sync_step_loads_files_and_survives_bad_ones(tmp_path, monkeypatch, capsys):
    env, db = setup(tmp_path, monkeypatch)
    from deal_radar.config import Settings

    settings = Settings.from_env(env)
    folder = purchases_dir(db)
    folder.mkdir(parents=True)
    doc = to_doc([Transaction(date(2025, 1, 1), "2025-01-01", ("A",), "purchase", "Compra", 5.0, "USD")], "Fer", FER)
    (folder / f"{FER}.json").write_text(json.dumps(doc), encoding="utf-8")
    (folder / f"{ANA}.json").write_text("{roto", encoding="utf-8")
    (folder / "99999.json").write_text("{}", encoding="utf-8")
    (folder / f"{FER}.json.bak").write_text("{}", encoding="utf-8")
    store = Store(db)
    store.replace_purchases(ANA, [Transaction(date(2024, 1, 1), "", ("Vieja",), "purchase", "Compra", 1.0, "USD")])
    cli._sync_purchases(store, settings)
    out = capsys.readouterr().out
    assert [t.items for t in store.purchases(FER)] == [("A",)] and "Compras de Fer" in out
    assert [t.items for t in store.purchases(ANA)] == [("Vieja",)] and "se conserva lo guardado" in out  # archivo roto: no pisa
    assert "99999.json" in out and "no corresponde" in out
    store.close()


def test_purchases_command_without_file_uses_what_sync_stored(tmp_path, monkeypatch, capsys):
    env, db = setup(tmp_path, monkeypatch)
    store = Store(db)
    store.replace_purchases(ANA, [Transaction(date(2025, 3, 1), "", ("Hades",), "purchase", "Compra", 12.0, "USD")])
    store.close()
    assert cli.main(["--env", str(env), "purchases"]) == 1  # Fer (el primero) no tiene nada guardado
    assert "No hay compras guardadas de Fer" in capsys.readouterr().out
    assert cli.main(["--env", str(env), "purchases", "--member", "Ana", "--dolar", "none"]) == 0
    out = capsys.readouterr().out
    assert "1 transacciones" in out and "12.00" in out
    assert cli.main(["--env", str(env), "purchases", "--member", "Zoe"]) == 1


def test_gift_row_keeps_the_real_payment_method_not_the_recipient():
    from deal_radar.purchases import parse_history

    row = """<table><tr class="wallet_table_row"><td class="wht_date">1 ene. 2026</td>
      <td class="wht_items">Juego<div class="wth_payment">Regalo enviado a alguien</div></td>
      <td class="wht_type ">Compra como regalo Visa **10</td><td class="wht_total">$5.00 USD</td></tr></table>"""
    [t] = parse_history(row)
    assert t.kind == "gift" and payment_kind(t.payment) == "tarjeta"


def test_web_purchases_tab_uses_stored_history_when_no_path_is_set(tmp_path, monkeypatch):
    env, db = setup(tmp_path, monkeypatch)
    settings = Settings.from_env(env)
    store = Store(db)
    try:
        assert cli._purchases_payload(store, settings, "", "none") is None  # nadie tiene historial
        store.replace_purchases(ANA, [Transaction(date(2025, 3, 1), "", ("Hades",), "purchase", "Compra", 12.0, "USD", "tarjeta")])
        payload = cli._purchases_payload(store, settings, "", "none")  # Fer no tiene: toma el primero que sí
        view = payload["views"]["Ana"]; assert payload["order"] == ["Ana"] and view["count"] == 1
        assert view["currencies"][0]["net"] == 12.0 and payload["games"][0]["title"] == "Hades"
        assert "tarjeta" not in json.dumps(payload)  # solo agregados, nada de medios de pago
        assert "No encuentro" in cli._purchases_payload(store, settings, str(tmp_path / "no.html"), "none")["error"]
    finally:
        store.close()


def _summary_book(path):
    wb = Workbook()
    wb.active.title = "Resumen"
    usd = wb.create_sheet("Compras USD")
    usd.append(["Fecha", "Juego / artículo", "Tipo", "Pago", "Precio lista", "Descuento", "Total", "Movimiento Cartera", "Saldo Cartera"])
    usd.append(["12 dic 2026", "Colt Canyon + Monsters are Coming!", "Compra", "MC 02", 12.98, -0.73, 3.48, None, None])
    usd.append(["5 sep 2026", "The Scouring (a OtroUsuario)", "Regalo", "Cartera 0.84 + MC 2.15", 12.99, None, 12.99, -0.84, 0])
    usd.append(["16 ago 2026", "Carga de Cartera", "Carga", "Clave de producto", 10, None, 10, 10, 20])
    usd.append(["29 ago 2024", "Vermintide 2 - 5 DLC", "Reembolso", "A la Cartera", None, None, 4.95, 4.95, 5])
    usd.append(["1 ene 2024", "Algo en juego", "En juego", "Cartera", 9.99, None, 9.99, -9.99, 0])
    ars = wb.create_sheet("Compras ARS")
    ars.append(["Fecha", "Juego / artículo", "Tipo", "Pago", "Precio lista", "Descuento", "Total", "Movimiento Cartera", "Saldo Cartera"])
    ars.append(["18 nov 2023", "SIGNALIS", "Compra", "MC 06", 1239.99, -0.11, 1101.39, None, None])
    wb.save(path)


def test_summary_workbook_with_a_sheet_per_currency(tmp_path):
    book = tmp_path / "niko.xlsx"
    _summary_book(book)
    transactions, _ = read_history(book)
    got = {t.items: t for t in transactions}
    cart = got[("Colt Canyon", "Monsters are Coming!")]
    assert (cart.kind, cart.total, cart.currency, cart.payment, cart.list_price, cart.discount_pct) == ("purchase", 3.48, "USD", "tarjeta", 12.98, 73)
    gift = got[("The Scouring",)]
    assert (gift.kind, gift.payment, gift.wallet_change) == ("gift", "mixto", -0.84)  # sin «(a destinatario)» ni dígitos
    assert got[("Crédito de la Cartera",)].kind == "wallet" and got[("Crédito de la Cartera",)].payment == "clave"
    assert got[("Vermintide 2 - 5 DLC",)].kind == "refund" and got[("Vermintide 2 - 5 DLC",)].list_price is None
    assert got[("Algo en juego",)].kind == "ingame" and got[("SIGNALIS",)].currency == "ARS"
    assert [t.day for t in transactions] == sorted((t.day for t in transactions), reverse=True)
    from deal_radar.purchases import summarize

    usd = summarize(transactions).by_currency["USD"]
    assert round(usd.spent, 2) == 3.48 + 12.99 + 9.99 and usd.refunded == 4.95 and usd.gifts == 12.99 and usd.topups == 10
    text = json.dumps(to_doc(transactions, "Niko", "1"), ensure_ascii=False)
    assert "MC" not in text and "OtroUsuario" not in text and "0.84 +" not in text  # ni tarjeta ni destinatarios
