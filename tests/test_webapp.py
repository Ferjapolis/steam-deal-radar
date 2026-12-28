from __future__ import annotations

import http.client
import json
import sys
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from deal_radar import webapp
from deal_radar.config import Member
from deal_radar.webapp import WebApp, clean_name, make_handler, next_auto, parse_profile, resolve_profile, sync_due, write_env, write_members

ID = "76561190000000001"
ID2 = "76561190000000002"


def test_parse_profile_accepts_ids_links_and_aliases():
    assert parse_profile(ID) == ("id", ID)
    assert parse_profile(f"https://steamcommunity.com/profiles/{ID}/") == ("id", ID)
    assert parse_profile("https://steamcommunity.com/id/ejemplo") == ("vanity", "ejemplo")
    assert parse_profile("steamcommunity.com/id/mi-alias/games") == ("vanity", "mi-alias")
    assert parse_profile("ejemplo") == ("vanity", "ejemplo")
    for bad in ("", "x", "https://evil.example/id/ejemplo extra?", "a b"):
        with pytest.raises(ValueError):
            parse_profile(bad)


def test_resolve_profile_uses_xml_without_key_and_hides_the_key_in_errors():
    xml = f"<profile><steamID64>{ID}</steamID64><steamID>Niko</steamID></profile>"
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, text=xml)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert resolve_profile(client, "vanity", "ejemplo", None) == (ID, "Niko")
    assert seen[0].host == "steamid.io"  # primero steamid.io; como no entiende la respuesta, sigue con Steam
    assert seen[-1].host == "steamcommunity.com" and seen[-1].params["xml"] == "1"
    assert resolve_profile(client, "id", ID2, None) == (ID2, None)

    boom = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(LookupError) as exc:
        resolve_profile(boom, "vanity", "ejemplo", "SECRETKEY")
    assert "SECRETKEY" not in str(exc.value)
    empty = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<response><error>x</error></response>")))
    with pytest.raises(LookupError):
        resolve_profile(empty, "vanity", "nadie", None)


def test_write_members_roundtrip_and_backup(tmp_path):
    from deal_radar.config import load_members

    path = tmp_path / "family.toml"
    write_members(path, [Member("Fer", ID)])
    write_members(path, [Member("Fer", ID), Member('Ñandú "el" Rata', ID2)])
    assert load_members(path) == [Member("Fer", ID), Member('Ñandú "el" Rata', ID2)]
    assert (tmp_path / "family.toml.bak").exists()
    assert clean_name("  Ana   María ") == "Ana María"
    for bad in ("", "x" * 41, "a\x00b"):
        with pytest.raises(ValueError):
            clean_name(bad)


def test_write_env_changes_only_the_asked_keys(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes("\ufeffCOUNTRY=AR\r\n# nota\r\nSTEAM_API_KEY=\r\nOTRA=1\r\n".encode("utf-8"))
    write_env(env, {"STEAM_API_KEY": "abc123", "GGDEALS_API_KEY": "zzz"})
    text = env.read_bytes().decode("utf-8")
    assert text == "COUNTRY=AR\r\n# nota\r\nSTEAM_API_KEY=abc123\r\nOTRA=1\r\nGGDEALS_API_KEY=zzz\r\n"


def test_sync_runs_once_a_day_from_the_chosen_time_and_retries_failures():
    ws = {"auto_enabled": True, "auto_time": "16:00"}
    at = lambda h, m=0: datetime(2026, 12, 23, h, m)
    assert not sync_due(at(15, 59), ws, {}, False)
    assert sync_due(at(16, 0), ws, {}, False)
    assert not sync_due(at(16, 0), ws, {}, True)  # ya hay uno corriendo
    assert not sync_due(at(18), ws, {"last_ok_day": "2026-12-23"}, False)  # ya salió bien hoy
    assert sync_due(at(18), ws, {"last_ok_day": "2026-12-22"}, False)  # el de ayer no cuenta
    failed = {"attempts_day": "2026-12-23", "attempts": 1, "last_attempt": at(16, 5).isoformat()}
    assert not sync_due(at(16, 20), ws, failed, False)  # espera 30 minutos
    assert sync_due(at(16, 40), ws, failed, False)
    assert not sync_due(at(20), ws, {**failed, "attempts": 3}, False)  # tope de 3 por día
    assert not sync_due(at(18), {**ws, "auto_enabled": False}, {}, False)
    assert next_auto(at(10), ws, {}) == at(16)
    assert next_auto(at(18), ws, {"last_ok_day": "2026-12-23"}) == datetime(2026, 12, 24, 16, 0)
    assert next_auto(at(10), {**ws, "auto_enabled": False}, {}) is None


# --- la API con un servidor real y un "sync" de mentira ----------------------------------------


@pytest.fixture
def server(tmp_path, monkeypatch):
    for key in ("STEAM_API_KEY", "ITAD_API_KEY", "GGDEALS_API_KEY", "STEAM_ID64", "FAMILY_PATH", "DB_PATH", "COUNTRY"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text(f"DB_PATH={tmp_path / 'data' / 'x.duckdb'}\nFAMILY_PATH={tmp_path / 'family.toml'}\n", encoding="utf-8")
    write_members(tmp_path / "family.toml", [Member("Fer", ID)])
    out = tmp_path / "web"
    out.mkdir()
    (out / "index.html").write_text("<h1>hola</h1>", encoding="utf-8")
    built = []
    sync_cmd = [sys.executable, "-c", "print('Wishlist de Fer: 3 juegos'); print('listo')"]

    def make(lan=False):
        app = WebApp(env_path=env, out_dir=out, rebuild=lambda cut, kind: built.append((cut, kind)), lan=lan, token="secreto", sync_cmd=sync_cmd)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, out))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return app, httpd

    made = []

    def factory(lan=False):
        app, httpd = make(lan)
        made.append(httpd)
        return app, httpd.server_port, built, tmp_path

    yield factory
    for httpd in made:
        httpd.shutdown()
        httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    raw = None
    if body is not None:
        raw = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
    conn.request(method, path, raw, h)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    try:
        return response.status, json.loads(data)
    except ValueError:
        return response.status, data


def test_status_never_exposes_secrets_and_serves_the_page(server, monkeypatch):
    app, port, _, _ = server()
    monkeypatch.setenv("STEAM_API_KEY", "TOPSECRET")
    code, body = call(port, "GET", "/api/status")
    assert code == 200
    assert body["keys"] == {"STEAM_API_KEY": True, "ITAD_API_KEY": False, "GGDEALS_API_KEY": False}
    assert "TOPSECRET" not in json.dumps(body)
    assert body["members"] == [{"name": "Fer", "id_tail": ID[-4:], "last_purchase": None}] and ID not in json.dumps(body)
    assert body["auto"]["enabled"] is True and body["auto"]["time"] == "16:00"
    assert call(port, "GET", "/")[1] == b"<h1>hola</h1>"
    assert call(port, "GET", "/api/status", headers={"Host": "evil.example"})[0] == 403  # DNS rebinding


def test_writes_require_json_and_same_origin(server):
    _, port, _, _ = server()
    assert call(port, "POST", "/api/sync", {}, {"Content-Type": "text/plain"})[0] == 415
    assert call(port, "POST", "/api/sync", {}, {"Origin": "http://evil.example"})[0] == 403
    assert call(port, "POST", "/api/nada", {})[0] == 404


def test_manual_sync_runs_logs_and_rebuilds(server):
    app, port, built, _ = server()
    assert call(port, "POST", "/api/sync", {})[0] == 202
    for _ in range(100):
        _, st = call(port, "GET", "/api/status")
        if not st["sync"]["running"]:
            break
        time.sleep(0.1)
    assert st["sync"]["ok"] is True and st["sync"]["trigger"] == "manual"
    assert st["sync"]["log"] == ["Wishlist de Fer: 3 juegos", "listo"]
    assert built == [(50, "bolsa")]  # armó de nuevo el resumen al terminar
    state = json.loads((Path(app.state_file)).read_text(encoding="utf-8"))
    assert state["last_ok_day"] == datetime.now().date().isoformat() and state["attempts"] == 1


def test_second_sync_while_running_is_rejected(server):
    app, port, _, _ = server()
    app.sync_cmd = [sys.executable, "-c", "import time; time.sleep(1.5)"]
    assert call(port, "POST", "/api/sync", {})[0] == 202
    assert call(port, "POST", "/api/sync", {})[0] == 409


def test_add_and_remove_members(server, monkeypatch):
    app, port, _, tmp = server()
    monkeypatch.setattr(webapp, "make_client", lambda timeout=15: httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text=f"<profile><steamID64>{ID2}</steamID64><steamID>Niko</steamID></profile>"))))
    code, body = call(port, "POST", "/api/members", {"name": "", "profile": "https://steamcommunity.com/id/ejemplo"})
    assert code == 201 and body == {"name": "Niko"}
    assert [m["name"] for m in call(port, "GET", "/api/status")[1]["members"]] == ["Fer", "Niko"]
    assert call(port, "POST", "/api/members", {"name": "Otro", "profile": ID2})[0] == 400  # mismo perfil
    assert call(port, "POST", "/api/members", {"name": "niko", "profile": ID})[0] == 400  # mismo nombre
    assert call(port, "POST", "/api/members", {"name": "X", "profile": "###"})[0] == 400
    assert call(port, "DELETE", "/api/members/Niko", {})[0] == 200
    assert call(port, "DELETE", "/api/members/Niko", {})[0] == 404
    assert call(port, "DELETE", "/api/members/Fer", {})[0] == 400  # no puede quedar vacío
    assert "Niko" not in (tmp / "family.toml").read_text(encoding="utf-8")


def test_lookup_member_checks_the_profile_before_adding(server, monkeypatch):
    app, port, _, tmp = server()

    def handler(request):
        if request.url.host == "steamid.io":
            return httpx.Response(200, text=(
                '<code>interpreted as <code>customURL</code>'
                f'<dt>steamID64</dt><dd><a href="https://steamid.io/lookup/{ID2}">{ID2}</a></dd>'
                '<a title="add Niko to your Steam friends">add friend</a>'))
        if "GetWishlist" in request.url.path:
            return httpx.Response(200, json={"response": {"items": [{"appid": 10}]}})
        return httpx.Response(200, json={"response": {}})

    monkeypatch.setattr(webapp, "make_client", lambda timeout=15: httpx.Client(transport=httpx.MockTransport(handler)))
    code, body = call(port, "POST", "/api/members/lookup", {"profile": "https://steamcommunity.com/id/ejemplo"})
    assert code == 200
    assert body["name"] == "Niko" and body["id_tail"] == ID2[-4:] and body["source"] == "steamid.io" and body["already"] is False
    assert body["checks"]["wishlist"] == {"ok": True, "count": 1}
    assert body["checks"]["library"]["ok"] is None  # sin STEAM_API_KEY no se puede comprobar
    assert ID2 not in json.dumps(body)  # el SteamID64 completo no sale del servidor
    assert "Niko" not in (tmp / "family.toml").read_text(encoding="utf-8")  # buscar no agrega nada
    assert call(port, "POST", "/api/members/lookup", {"profile": "###"})[0] == 400


def test_upload_purchases_loads_history_and_reports_the_last_purchase(server, monkeypatch):
    import base64
    from datetime import date

    from deal_radar.db import Store
    from deal_radar.purchases import Transaction

    app, port, built, tmp = server()

    def tx(day, item, total=5.0):
        return Transaction(day, day.isoformat(), (item,), "purchase", "Compra", total, "USD", "cartera")

    rows = [tx(date(2025, 1, 1), "Juego Uno"), tx(date(2026, 3, 5), "Juego Dos"), tx(date(2025, 6, 1), "Juego Tres")]
    monkeypatch.setattr(webapp, "read_history", lambda path: (list(rows), None))
    path = "/api/members/Fer/purchases"
    html = base64.b64encode(b"<html>historial</html>").decode()

    assert call(port, "GET", "/api/status")[1]["members"][0]["last_purchase"] is None
    code, body = call(port, "POST", path, {"filename": "historial.html", "data": html})
    assert code == 200 and body["count"] == 3 and body["last"]["date"] == "2026-03-05"
    assert body["last"]["title"] == "Juego Dos" and body["last"]["count"] == 3
    assert built  # armó el resumen de nuevo
    assert call(port, "GET", "/api/status")[1]["members"][0]["last_purchase"]["date"] == "2026-03-05"
    store = Store(app.db_path)
    try:
        assert len(store.purchases(ID)) == 3
    finally:
        store.close()
    assert not list(tmp.rglob("historial.*"))  # el archivo subido no se guarda

    rows[:] = rows[:1]  # un export a medias no pisa lo guardado sin confirmar
    code, body = call(port, "POST", path, {"filename": "historial.html", "data": html})
    assert code == 409 and body["can_force"] is True
    assert call(port, "POST", path, {"filename": "historial.html", "data": html, "force": True})[0] == 200

    assert call(port, "POST", path, {"filename": "historial.pdf", "data": html})[0] == 400  # solo html o xlsx
    assert call(port, "POST", path, {"filename": "h.html", "data": "###"})[0] == 400
    assert call(port, "POST", "/api/members/Nadie/purchases", {"filename": "h.html", "data": html})[0] == 404
    monkeypatch.setattr(webapp, "read_history", lambda path: ([], None))
    assert call(port, "POST", path, {"filename": "h.html", "data": html})[0] == 400  # no reconoció nada


def test_keys_are_write_only_and_validated(server):
    _, port, _, tmp = server()
    assert call(port, "POST", "/api/keys", {"STEAM_API_KEY": "abc123DEF"})[0] == 200
    assert "STEAM_API_KEY=abc123DEF" in (tmp / ".env").read_text(encoding="utf-8")
    assert call(port, "GET", "/api/status")[1]["keys"]["STEAM_API_KEY"] is True
    assert call(port, "POST", "/api/keys", {"STEAM_API_KEY": "a\nSTEAM_ID64=1"})[0] == 400  # sin inyectar líneas
    assert call(port, "POST", "/api/keys", {"OTRA": "x"})[0] == 400
    assert call(port, "POST", "/api/keys", {"STEAM_API_KEY": ""})[0] == 200  # vaciar
    assert call(port, "GET", "/api/status")[1]["keys"]["STEAM_API_KEY"] is False


def test_settings_validate_and_rebuild_on_min_cut_change(server):
    app, port, built, _ = server()
    assert call(port, "POST", "/api/settings", {"min_cut": 70, "auto_time": "09:30", "auto_enabled": False})[0] == 200
    st = call(port, "GET", "/api/status")[1]
    assert st["settings"]["min_cut"] == 70 and st["auto"] == {"enabled": False, "time": "09:30", "next": None}
    assert built == [(70, "bolsa")]
    assert call(port, "POST", "/api/settings", {"min_cut": 0})[0] == 400
    assert call(port, "POST", "/api/settings", {"auto_time": "25:00"})[0] == 400
    assert call(port, "POST", "/api/settings", {"min_cut": 70})[0] == 200 and built == [(70, "bolsa")]  # sin cambio, no rearma
    assert call(port, "POST", "/api/settings", {"fx_kind": "tarjeta"})[0] == 200
    assert built[-1] == (70, "tarjeta") and call(port, "GET", "/api/status")[1]["settings"]["fx_kind"] == "tarjeta"
    assert call(port, "POST", "/api/settings", {"fx_kind": "none"})[0] == 200 and built[-1] == (70, "none")
    assert call(port, "POST", "/api/settings", {"fx_kind": "euro"})[0] == 400
    assert call(port, "POST", "/api/settings", {"purchases_path": "no/existe.html"})[0] == 400
    assert call(port, "POST", "/api/settings", {"purchases_path": ""})[0] == 200
    assert call(port, "GET", "/api/status")[1]["settings"]["uses_deck"] is False
    n = len(built)
    assert call(port, "POST", "/api/settings", {"uses_deck": True})[0] == 200 and len(built) == n + 1  # cambia los veredictos: rearma
    assert app.uses_deck() and call(port, "GET", "/api/status")[1]["settings"]["uses_deck"] is True
    assert call(port, "POST", "/api/settings", {"uses_deck": True})[0] == 200 and len(built) == n + 1  # sin cambio, no rearma
    assert call(port, "GET", "/api/status")[1]["settings"]["tax_extra"] == 0.0
    assert call(port, "POST", "/api/settings", {"tax_extra": 2.5})[0] == 200 and len(built) == n + 2  # cambia los pesos con impuestos: rearma
    assert app.tax_extra() == 2.5 and call(port, "GET", "/api/status")[1]["settings"]["tax_extra"] == 2.5
    assert call(port, "POST", "/api/settings", {"tax_extra": 2.5})[0] == 200 and len(built) == n + 2
    assert call(port, "POST", "/api/settings", {"tax_extra": 40})[0] == 400 and call(port, "POST", "/api/settings", {"tax_extra": -1})[0] == 400


def test_lan_mode_needs_the_admin_token_only_for_remote_clients(server, monkeypatch):
    app, port, _, _ = server(lan=True)
    assert call(port, "GET", "/api/status")[1]["needs_token"] is True
    # desde esta misma máquina no hace falta; se simula un cliente remoto con otro Handler
    monkeypatch.setattr("http.server.BaseHTTPRequestHandler.address_string", lambda self: "x")
    handler = make_handler(app, app.out_dir)
    sent = []

    class Fake(handler):
        def __init__(self):
            self.headers = {"Content-Type": "application/json", "Host": "h", "X-Admin-Token": "mal"}
            self.client_address = ("192.168.1.50", 1234)
            self._json = lambda code, body: sent.append(code)

    fake = Fake()
    assert fake._write_allowed() is False and sent == [401]
    fake.headers["X-Admin-Token"] = "secreto"
    assert fake._write_allowed() is True
