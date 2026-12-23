from datetime import datetime, timedelta

from deal_radar import cli
from deal_radar.db import Store


NOW = datetime(2026, 12, 23, 12, 0, 0)


def test_stale_prices_skips_recent_and_remembers_unpriced(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    store.save_external(1, cli.PRICE_CHECK, {"priced": True}, NOW - timedelta(hours=2))    # reciente: no se pide
    store.save_external(2, cli.PRICE_CHECK, {"priced": True}, NOW - timedelta(hours=13))   # vencido: se pide
    store.save_external(3, cli.PRICE_CHECK, {"priced": False}, NOW - timedelta(hours=30))  # sin precio, hace poco: no se pide
    store.save_external(4, cli.PRICE_CHECK, {"priced": False}, NOW - timedelta(days=4))    # sin precio, vencido: se pide
    assert cli._stale_prices(store, [1, 2, 3, 4, 5], NOW, force=False) == [2, 4, 5]        # 5 nunca consultado
    assert cli._stale_prices(store, [1, 2, 3, 4, 5], NOW, force=True) == [1, 2, 3, 4, 5]   # sync --full
    store.close()


def test_upcoming_details_are_renewed_only_after_a_few_days():
    fresh = {"coming_soon": True, "fetched_at": (NOW - timedelta(days=1)).isoformat()}
    old = {"coming_soon": True, "fetched_at": (NOW - timedelta(days=4)).isoformat()}
    legacy = {"coming_soon": True}  # ficha vieja sin fecha: se pide una vez y queda fechada
    released = {"coming_soon": False, "fetched_at": (NOW - timedelta(days=90)).isoformat()}
    assert not cli._details_stale(fresh, NOW, False) and cli._details_stale(old, NOW, False)
    assert cli._details_stale(legacy, NOW, False) and not cli._details_stale(released, NOW, False)
    assert cli._details_stale(fresh, NOW, True)
