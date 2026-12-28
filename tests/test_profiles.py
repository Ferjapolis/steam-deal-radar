from __future__ import annotations

import httpx
import pytest

from deal_radar import http as http_mod
from deal_radar.profiles import Profile, check_profile, find_profile, lookup_steamid_io, parse_steamid_io

ID = "76561190000000001"


def page(kind: str = "customURL", name: str = "Ejemplo &amp; Co") -> str:
    """Recorte de la respuesta de steamid.io (datos inventados)."""
    return f"""
    <span>input <code data-role="input">ejemplo</code> interpreted as <code>{kind}</code></span>
    <dl class="panel-body dl-horizontal">
      <dt class="key">steamID</dt><dd class="value short"><a id="a" href="https://steamid.io/lookup/STEAM_0:1:1">STEAM_0:1:1</a></dd>
      <dt class="key">steamID64</dt><dd class="value short"><a href="https://steamid.io/lookup/{ID}">{ID}</a></dd>
    </dl>
    <div class="panel-footer"><a data-steamid64="{ID}" title="add {name} to your Steam friends">add friend</a></div>
    """


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_steamid_io_reads_id_name_and_interpretation():
    assert parse_steamid_io(page()) == Profile(ID, "Ejemplo & Co", "steamid.io", "customURL")
    assert parse_steamid_io("<html>nada</html>") is None


def test_lookup_steamid_io_requires_the_expected_reading_and_handles_not_found():
    seen = []

    def ok(request):
        seen.append(request.url)
        return httpx.Response(200, text=page())

    http = client(ok)
    assert lookup_steamid_io(http, "vanity", "ejemplo").steamid64 == ID
    assert seen[0].host == "steamid.io" and seen[0].path == "/lookup/ejemplo"
    # un alias que steamid.io lee como otra cosa no es el alias que pidió la persona
    assert lookup_steamid_io(client(lambda r: httpx.Response(200, text=page("steamID3"))), "vanity", "ejemplo") is None
    assert lookup_steamid_io(client(lambda r: httpx.Response(200, text=page("steamID64"))), "id", ID).steamid64 == ID
    assert lookup_steamid_io(client(lambda r: httpx.Response(500)), "vanity", "nadie") is None  # así responde un alias inexistente


def test_find_profile_prefers_steamid_io_and_falls_back_to_steam():
    hosts = []

    def only_steamid_io(request):
        hosts.append(request.url.host)
        return httpx.Response(200, text=page())

    assert find_profile(client(only_steamid_io), "vanity", "ejemplo", None).source == "steamid.io"
    assert hosts == ["steamid.io"]

    xml = f"<profile><steamID64>{ID}</steamID64><steamID>Ejemplo</steamID></profile>"

    def steamid_io_down(request):
        if request.url.host == "steamid.io":
            raise httpx.ConnectError("sin red")
        return httpx.Response(200, text=xml)

    found = find_profile(client(steamid_io_down), "vanity", "ejemplo", None)
    assert (found.steamid64, found.name, found.source) == (ID, "Ejemplo", "steam")

    def not_anywhere(request):
        return httpx.Response(500) if request.url.host == "steamid.io" else httpx.Response(200, text="<response><error>x</error></response>")

    with pytest.raises(LookupError):
        find_profile(client(not_anywhere), "vanity", "nadie", None)


def test_check_profile_reports_wishlist_and_library_without_leaking_the_key(monkeypatch):
    monkeypatch.setattr(http_mod, "_sleep", lambda s: None)

    def handler(request):
        if "GetWishlist" in request.url.path:
            return httpx.Response(200, json={"response": {"items": [{"appid": 10}, {"appid": 20}]}})
        return httpx.Response(200, json={"response": {}})  # biblioteca privada

    checks = check_profile(client(handler), ID, "SECRETKEY")
    assert checks["wishlist"] == {"ok": True, "count": 2}
    assert checks["library"] == {"ok": False, "detail": "privada"}

    no_key = check_profile(client(handler), ID, None)
    assert no_key["library"]["ok"] is None

    def boom(request):
        if "GetOwnedGames" in request.url.path:
            return httpx.Response(403)
        return httpx.Response(200, json={"response": {}})  # wishlist vacía

    broken = check_profile(client(boom), ID, "SECRETKEY")
    assert broken["wishlist"]["ok"] is False
    assert broken["library"] == {"ok": None, "detail": "no se pudo comprobar"}
    assert "SECRETKEY" not in str(broken)
