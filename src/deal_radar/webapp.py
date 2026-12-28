"""Servidor local de la web: archivos del resumen + API para sync, integrantes y ajustes.

Lo que cambia datos (correr sync, agregar integrantes, guardar claves) solo acepta POST/DELETE con
JSON, desde la misma página (cabecera Origin) y, si se abrió con `--lan`, con un código de
administrador que se imprime en la consola (las conexiones desde esta misma máquina no lo necesitan).
Las claves de API se guardan en `.env` y nunca se devuelven: la web solo sabe si están cargadas.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse

import httpx

from .config import Member, Settings
from .db import Store
from .fx import DEFAULT_KIND, KINDS, NONE
from .http import make_client
from .profiles import check_profile, find_profile
from .purchases import read_history
from .purchases_import import IncompleteHistory, clean, purchases_dir, to_doc, write_doc

KEY_NAMES = ("STEAM_API_KEY", "ITAD_API_KEY", "GGDEALS_API_KEY")
LOG_LINES = 400
MAX_ATTEMPTS_PER_DAY = 3
RETRY_AFTER = timedelta(minutes=30)
DEFAULT_SETTINGS = {"auto_enabled": True, "auto_time": "16:00", "min_cut": None, "fx_kind": DEFAULT_KIND, "purchases_path": "", "uses_deck": False, "tax_extra": 0.0}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


# ---------- piezas puras (con tests) -------------------------------------------------------


def parse_profile(text: str) -> tuple[str, str]:
    """('id', steamid64) o ('vanity', alias) a partir de un SteamID64, un link de perfil o un alias."""
    text = (text or "").strip()
    if re.fullmatch(r"\d{17}", text):
        return "id", text
    if match := re.search(r"steamcommunity\.com/profiles/(\d{17})", text):
        return "id", match.group(1)
    if match := re.search(r"steamcommunity\.com/id/([A-Za-z0-9_-]{2,64})", text):
        return "vanity", match.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{2,64}", text):
        return "vanity", text
    raise ValueError("No reconozco ese perfil: pegá el link (steamcommunity.com/id/... o /profiles/...) o el SteamID64.")


def resolve_profile(http: httpx.Client, kind: str, value: str, api_key: str | None) -> tuple[str, str | None]:
    """(steamid64, nombre del perfil si se conoce). Los errores no incluyen la URL (llevaría la clave)."""
    if kind == "id":
        return value, None
    profile = find_profile(http, kind, value, api_key)
    return profile.steamid64, profile.name


def clean_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name or len(name) > 40 or any(ord(c) < 32 for c in name):
        raise ValueError("El nombre tiene que tener entre 1 y 40 caracteres.")
    return name


def write_members(path: Path, members: list[Member]) -> None:
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    lines = [
        "# Integrantes del grupo familiar (se edita desde la web, pestaña Ajustes, o a mano).",
        "# El SteamID64 son 17 dígitos. Wishlist y \"Detalles del juego\" de cada perfil tienen que estar en Público.",
        "",
    ]
    for m in members:
        lines += ["[[member]]", f"name = {json.dumps(m.name, ensure_ascii=False)}", f'steamid = "{m.steamid}"', ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_env(path: Path, values: dict[str, str]) -> None:
    """Pone o cambia variables en .env sin tocar el resto de las líneas."""
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    seen: set[str] = set()
    for i, raw in enumerate(lines):
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in values:
                lines[i] = f"{key}={values[key]}"
                seen.add(key)
    lines += [f"{key}={value}" for key, value in values.items() if key not in seen]
    path.write_text(nl.join(lines) + nl, encoding="utf-8")


def sync_due(now: datetime, ws: dict, state: dict, running: bool) -> bool:
    """¿Toca correr el sync automático? Una vez al día, desde la hora elegida; si falla se reintenta
    cada 30 minutos, hasta 3 veces."""
    if not ws["auto_enabled"] or running:
        return False
    hour, minute = map(int, ws["auto_time"].split(":"))
    if now < now.replace(hour=hour, minute=minute, second=0, microsecond=0):
        return False
    today = now.date().isoformat()
    if state.get("last_ok_day") == today:
        return False
    attempts = state.get("attempts", 0) if state.get("attempts_day") == today else 0
    if attempts >= MAX_ATTEMPTS_PER_DAY:
        return False
    last = state.get("last_attempt")
    return not (last and now - datetime.fromisoformat(last) < RETRY_AFTER)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def next_auto(now: datetime, ws: dict, state: dict) -> datetime | None:
    if not ws["auto_enabled"]:
        return None
    hour, minute = map(int, ws["auto_time"].split(":"))
    today_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if state.get("last_ok_day") == now.date().isoformat():
        return today_at + timedelta(days=1)
    return today_at  # si ya pasó y no corrió hoy, está pendiente


# ---------- la aplicación ------------------------------------------------------------------


class WebApp:
    def __init__(
        self,
        *,
        env_path: Path,
        out_dir: Path,
        rebuild: Callable[[int, str], None],
        default_min_cut: int = 50,
        lan: bool = False,
        token: str | None = None,
        sync_cmd: list[str] | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.env_path = env_path
        self.out_dir = out_dir
        self._rebuild = rebuild
        self.default_min_cut = default_min_cut
        self.lan = lan
        self.token = token or secrets.token_urlsafe(9)
        self.sync_cmd = sync_cmd or [sys.executable, "-m", "deal_radar.cli", "--env", str(env_path), "sync"]
        self.clock = clock
        self.lock = threading.Lock()
        self.job: dict = {"running": False, "trigger": None, "started_at": None, "finished_at": None, "ok": None}
        self.log: deque[str] = deque(maxlen=LOG_LINES)
        self.rebuild_pending = False
        self.rebuild_error: str | None = None
        self._last_purchase: dict[str, tuple[int, dict | None]] = {}
        self.stop = threading.Event()
        settings = self.settings()
        self.dir = settings.db_path.parent
        self.settings_file = self.dir / "web_settings.json"
        self.state_file = self.dir / "web_state.json"
        self.db_path = settings.db_path

    # --- archivos de estado
    def settings(self) -> Settings:
        return Settings.from_env(self.env_path)

    def web_settings(self) -> dict:
        ws = dict(DEFAULT_SETTINGS)
        try:
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
            ws.update({k: saved[k] for k in DEFAULT_SETTINGS if k in saved})
        except (OSError, ValueError):
            pass
        if not _TIME.fullmatch(str(ws["auto_time"])):
            ws["auto_time"] = DEFAULT_SETTINGS["auto_time"]
        return ws

    def save_web_settings(self, ws: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings_file.write_text(json.dumps(ws, indent=2), encoding="utf-8")

    def state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_state(self, state: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def min_cut(self) -> int:
        value = self.web_settings()["min_cut"]
        return int(value) if value else self.default_min_cut

    def purchases_path(self) -> str:
        return str(self.web_settings().get("purchases_path") or "")

    def uses_deck(self) -> bool:
        return bool(self.web_settings().get("uses_deck"))

    def tax_extra(self) -> float:
        try:
            return max(0.0, min(float(self.web_settings().get("tax_extra") or 0), 20.0))
        except (TypeError, ValueError):
            return 0.0

    def fx_kind(self) -> str:
        kind = self.web_settings()["fx_kind"]
        return kind if kind in (*KINDS, NONE) else DEFAULT_KIND

    # --- sync
    def start_sync(self, trigger: str) -> bool:
        with self.lock:
            if self.job["running"]:
                return False
            now = self.clock()
            self.job.update(running=True, trigger=trigger, started_at=now.isoformat(timespec="seconds"), finished_at=None, ok=None)
            self.log.clear()
        state = self.state()
        today = now.date().isoformat()
        state["attempts"] = (state.get("attempts", 0) if state.get("attempts_day") == today else 0) + 1
        state.update(attempts_day=today, last_attempt=now.isoformat(timespec="seconds"))
        self.save_state(state)
        threading.Thread(target=self._run_sync, daemon=True).start()
        return True

    def _run_sync(self) -> None:
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "160"}
        code = -1
        try:
            proc = subprocess.Popen(
                self.sync_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", bufsize=1, env=env,
            )
            for line in proc.stdout:  # type: ignore[union-attr]
                self.log.append(_ANSI.sub("", line.rstrip()))
            code = proc.wait()
        except OSError as exc:
            self.log.append(f"No pude lanzar el sync: {exc.__class__.__name__}")
        now = self.clock()
        state = self.state()
        state["last_result"] = "ok" if code == 0 else "error"
        if code == 0:
            state.update(last_ok=now.isoformat(timespec="seconds"), last_ok_day=now.date().isoformat())
        self.save_state(state)
        with self.lock:
            self.job.update(running=False, finished_at=now.isoformat(timespec="seconds"), ok=code == 0)
        if code == 0 or self.rebuild_pending:
            self.rebuild()

    # --- reconstruir data.json
    def rebuild(self) -> bool:
        with self.lock:
            if self.job["running"]:
                self.rebuild_pending = True  # la base la tiene el sync; se arma al terminar
                return False
            self.rebuild_pending = False
        try:
            self._rebuild(self.min_cut(), self.fx_kind())
            self.rebuild_error = None
            return True
        except (Exception, SystemExit) as exc:  # SystemExit: así avisan los comandos
            self.rebuild_error = f"No pude armar el resumen ({exc.__class__.__name__}); probá de nuevo cuando termine el sync."
            return False

    # --- automático
    def tick(self) -> None:
        now = self.clock()
        ws, state = self.web_settings(), self.state()
        if state.get("attempts_day") != now.date().isoformat() and self._ran_today_elsewhere(now):
            state["last_ok_day"] = now.date().isoformat()  # ya lo corrió la tarea programada u otro proceso
            self.save_state(state)
        if sync_due(now, ws, state, self.job["running"]):
            self.start_sync("auto")

    def last_db_run(self) -> datetime | None:
        """Hora local del último sync registrado en la base (None si está ocupada o no existe)."""
        try:
            import duckdb

            con = duckdb.connect(str(self.db_path), read_only=True)
            try:
                last = con.execute("SELECT max(ts) FROM sync_runs").fetchone()[0]
            finally:
                con.close()
        except Exception:  # base ocupada por un sync en curso, o sin base todavía
            return None
        return last.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None) if last else None

    def _ran_today_elsewhere(self, now: datetime) -> bool:
        last = self.last_db_run()
        return bool(last and last.date() == now.date())

    def scheduler(self) -> None:
        while not self.stop.wait(30):
            try:
                self.tick()
            except Exception:  # el automático nunca debe tumbar la web
                pass

    # --- datos para la página
    def members(self) -> list[Member]:
        try:
            return self.settings().members()
        except SystemExit:
            return []

    def status(self) -> dict:
        settings, ws, state = self.settings(), self.web_settings(), self.state()
        nxt = next_auto(self.clock(), ws, state)
        with self.lock:
            job = dict(self.job)
        return {
            "sync": {
                **job,
                "log": list(self.log)[-120:],
                "last_ok": state.get("last_ok"),
                "last_result": state.get("last_result"),
                "last_run": None if state.get("last_ok") or job["running"] else _iso(self.last_db_run()),
            },
            "auto": {"enabled": ws["auto_enabled"], "time": ws["auto_time"], "next": nxt.isoformat(timespec="minutes") if nxt else None},
            "settings": {"min_cut": self.min_cut(), "country": settings.country, "fx_kind": self.fx_kind(), "purchases_path": self.purchases_path(), "uses_deck": self.uses_deck(), "tax_extra": self.tax_extra()},
            "keys": {name: bool(os.environ.get(name)) for name in KEY_NAMES},
            "members": [{"name": m.name, "id_tail": m.steamid[-4:], "last_purchase": self.last_purchase(m.steamid)} for m in self.members()],
            "needs_token": self.lan,
            "rebuild_error": self.rebuild_error,
            "source": "ITAD" if settings.itad_api_key else "Steam",
        }

    def add_member(self, name: str, profile: str) -> Member:
        kind, value = parse_profile(profile)
        settings = self.settings()
        with make_client(timeout=15) as http:
            steamid, persona = resolve_profile(http, kind, value, settings.steam_api_key)
        name = clean_name(name or persona or "")
        members = self.members()
        if any(m.steamid == steamid for m in members):
            raise ValueError("Ese perfil ya está en el grupo.")
        if any(m.name.casefold() == name.casefold() for m in members):
            raise ValueError("Ya hay un integrante con ese nombre.")
        new = Member(name, steamid)
        write_members(settings.family_path, [*members, new])
        return new

    def last_purchase(self, steamid: str) -> dict | None:
        """La transacción más reciente del historial cargado de un integrante (de data/purchases/<id>.json)."""
        path = purchases_dir(self.db_path) / f"{steamid}.json"
        try:
            stamp = path.stat().st_mtime_ns
            cached = self._last_purchase.get(steamid)
            if cached and cached[0] == stamp:
                return cached[1]
            rows = json.loads(path.read_text(encoding="utf-8")).get("transactions") or []
        except (OSError, ValueError, AttributeError):
            return None
        dated = [r for r in rows if isinstance(r, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(r.get("date", "")))]
        last = max(dated, key=lambda r: r["date"], default=None)
        items = (last or {}).get("items") or []
        found = {"date": last["date"], "title": (items[0] if items else "") + (" y más" if len(items) > 1 else ""), "count": len(rows)} if last else None
        self._last_purchase[steamid] = (stamp, found)
        return found

    def upload_purchases(self, name: str, filename: str, content_b64: str, force: bool = False) -> dict:
        """Importa un historial de compras (HTML de Steam o planilla .xlsx) a un integrante y lo carga a la base."""
        member = next((m for m in self.members() if m.name == name), None)
        if member is None:
            raise KeyError(name)
        suffix = Path(filename or "").suffix.lower()
        if suffix not in (".html", ".htm", ".xlsx", ".xlsm"):
            raise ValueError("Subí la página guardada del historial de Steam (.html) o una planilla (.xlsx).")
        try:
            raw = base64.b64decode(content_b64, validate=True)
        except ValueError:
            raise ValueError("No pude leer el archivo.") from None
        if not raw:
            raise ValueError("El archivo está vacío.")
        with self.lock:
            if self.job["running"]:
                raise ValueError("Hay un sync en curso; esperá a que termine para cargar el historial.")
        with tempfile.TemporaryDirectory() as tmp:  # el archivo original no se guarda: tiene datos de pago
            path = Path(tmp) / f"historial{suffix}"
            path.write_bytes(raw)
            try:
                transactions, _ = read_history(path)
            except Exception:  # el parser de HTML/planilla no promete qué excepciones tira
                raise ValueError("No pude leer el archivo: ¿es el historial de compras de Steam o una planilla con sus columnas?") from None
        if not transactions:
            raise ValueError("No reconocí ninguna transacción. Tiene que ser la página completa del historial de compras de Steam o una planilla con sus columnas.")
        transactions = [clean(t) for t in transactions]
        doc = to_doc(transactions, member.name, member.steamid)
        out, before = write_doc(purchases_dir(self.db_path), member.steamid, doc, force=force)  # IncompleteHistory sube al handler
        try:
            store = Store(self.db_path)
            try:
                store.replace_purchases(member.steamid, transactions)
            finally:
                store.close()
        except Exception:
            raise ValueError("Guardé el archivo pero no pude cargarlo a la base (¿hay otro proceso usándola?). Corré un sync para cargarlo.") from None
        self.rebuild()
        return {"count": len(transactions), "before": before, "last": self.last_purchase(member.steamid)}

    def lookup_member(self, profile: str) -> dict:
        """Busca un perfil y comprueba qué se puede leer de él, sin agregarlo todavía."""
        kind, value = parse_profile(profile)
        settings = self.settings()
        with make_client(timeout=20) as http:
            found = find_profile(http, kind, value, settings.steam_api_key)
            checks = check_profile(http, found.steamid64, settings.steam_api_key)
        return {
            "name": found.name,
            "id_tail": found.steamid64[-4:],
            "source": found.source,
            "checks": checks,
            "already": any(m.steamid == found.steamid64 for m in self.members()),
        }

    def remove_member(self, name: str) -> None:
        members = self.members()
        kept = [m for m in members if m.name != name]
        if len(kept) == len(members):
            raise KeyError(name)
        if not kept:
            raise ValueError("El grupo tiene que tener al menos un integrante.")
        write_members(self.settings().family_path, kept)

    def save_keys(self, values: dict) -> list[str]:
        updates: dict[str, str] = {}
        for name, value in values.items():
            if name not in KEY_NAMES:
                raise ValueError(f"Clave desconocida: {name}")
            value = str(value or "").strip()
            if value and not re.fullmatch(r"[\w\-.:~+/=]{1,200}", value):
                raise ValueError(f"{name} tiene caracteres que no corresponden a una clave de API.")
            updates[name] = value
        if updates:
            write_env(self.env_path, updates)
            os.environ.update(updates)
        return list(updates)


# ---------- HTTP ---------------------------------------------------------------------------


def make_handler(app: WebApp, directory: Path):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(directory), **kw)

        def log_message(self, format, *args):  # no ensuciar la consola con el sondeo de estado
            if "/api/status" not in (str(args[0]) if args else ""):
                super().log_message(format, *args)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            super().end_headers()

        def _json(self, code: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _host_ok(self) -> bool:
            if app.lan:
                return True
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return host in ("127.0.0.1", "localhost", "::1")

        def _write_allowed(self) -> bool:
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                self._json(403, {"error": "Origen no permitido."})
                return False
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self._json(415, {"error": "Se espera JSON."})
                return False
            local = self.client_address[0] in ("127.0.0.1", "::1")
            if app.lan and not local and not secrets.compare_digest(self.headers.get("X-Admin-Token", ""), app.token):
                self._json(401, {"error": "Falta el código de administrador (se imprime en la consola donde corriste web --lan)."})
                return False
            return True

        def _body(self) -> dict:
            data = json.loads(self._raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError("Se espera un objeto JSON.")
            return data

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "Host no permitido."})
            if self.path.split("?")[0] == "/api/status":
                return self._json(200, app.status())
            if self.path.startswith("/api/"):
                return self._json(404, {"error": "No existe."})
            super().do_GET()

        def do_HEAD(self):
            if self._host_ok():
                super().do_HEAD()

        def do_POST(self):
            self._write(self.path.split("?")[0], "POST")

        def do_DELETE(self):
            self._write(self.path.split("?")[0], "DELETE")

        def _write(self, path: str, method: str) -> None:
            if not self._host_ok():
                return self._json(403, {"error": "Host no permitido."})
            length = int(self.headers.get("Content-Length") or 0)
            upload = method == "POST" and path.startswith("/api/members/") and path.endswith("/purchases")
            if length > (30_000_000 if upload else 16_384):  # el historial va en base64 dentro del JSON
                self.close_connection = True
                return self._json(413, {"error": "Pedido demasiado grande."})
            self._raw = self.rfile.read(length)  # se lee siempre: responder sin leerlo corta la conexión del cliente
            if not path.startswith("/api/"):
                return self._json(404, {"error": "No existe."})
            if not self._write_allowed():
                return
            try:
                self._json(*self._route(path, method))
            except KeyError:  # KeyError es un LookupError: va primero
                self._json(404, {"error": "No existe."})
            except (ValueError, LookupError) as exc:
                self._json(400, {"error": str(exc)})

        def _route(self, path: str, method: str) -> tuple[int, dict]:
            if method == "DELETE" and path.startswith("/api/members/"):
                app.remove_member(unquote(path.removeprefix("/api/members/")))
                return 200, {"ok": True}
            if method != "POST":
                return 404, {"error": "No existe."}
            body = self._body()
            if path.startswith("/api/members/") and path.endswith("/purchases"):
                name = unquote(path.removeprefix("/api/members/").removesuffix("/purchases"))
                try:
                    return 200, app.upload_purchases(name, str(body.get("filename", "")), str(body.get("data", "")), bool(body.get("force")))
                except IncompleteHistory as exc:
                    return 409, {"error": f"El archivo tiene {exc.new} transacciones y lo guardado {exc.old}: seguro está incompleto (¿faltó «Cargar más transacciones»?).", "can_force": True}
            if path == "/api/sync":
                started = app.start_sync("manual")
                return (202, {"started": True}) if started else (409, {"error": "Ya hay un sync en curso."})
            if path == "/api/members/lookup":
                return 200, app.lookup_member(str(body.get("profile", "")))
            if path == "/api/members":
                member = app.add_member(str(body.get("name", "")), str(body.get("profile", "")))
                return 201, {"name": member.name}
            if path == "/api/keys":
                return 200, {"saved": app.save_keys(body)}
            if path == "/api/settings":
                ws = app.web_settings()
                if "auto_enabled" in body:
                    ws["auto_enabled"] = bool(body["auto_enabled"])
                if "auto_time" in body:
                    if not _TIME.fullmatch(str(body["auto_time"])):
                        raise ValueError("La hora tiene que ser HH:MM.")
                    ws["auto_time"] = str(body["auto_time"])
                changed = False
                if "min_cut" in body:
                    cut = int(body["min_cut"])
                    if not 1 <= cut <= 95:
                        raise ValueError("El descuento objetivo va de 1 a 95.")
                    changed = cut != app.min_cut()
                    ws["min_cut"] = cut
                if "fx_kind" in body:
                    if body["fx_kind"] not in (*KINDS, NONE):
                        raise ValueError("Esa cotización no existe.")
                    changed = changed or body["fx_kind"] != app.fx_kind()
                    ws["fx_kind"] = body["fx_kind"]
                if "uses_deck" in body:
                    changed = changed or bool(body["uses_deck"]) != app.uses_deck()
                    ws["uses_deck"] = bool(body["uses_deck"])
                if "tax_extra" in body:
                    extra = float(body["tax_extra"])
                    if not 0 <= extra <= 20:
                        raise ValueError("Las percepciones van de 0 a 20 %.")
                    changed = changed or extra != app.tax_extra()
                    ws["tax_extra"] = extra
                if "purchases_path" in body:
                    text = str(body["purchases_path"]).strip().strip('"')
                    if text and not Path(text).is_file():
                        raise ValueError("No encuentro ese archivo en esta PC.")
                    changed = changed or text != app.purchases_path()
                    ws["purchases_path"] = text
                app.save_web_settings(ws)
                if changed:
                    app.rebuild()
                return 200, {"ok": True}
            return 404, {"error": "No existe."}

    return Handler


def serve_app(app: WebApp, port: int, *, open_browser: bool = True) -> None:
    from .web import lan_addresses

    handler = make_handler(app, app.out_dir)
    with ThreadingHTTPServer(("0.0.0.0" if app.lan else "127.0.0.1", port), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Web en {url} (Ctrl+C para salir)")
        if app.lan:
            for ip in lan_addresses():
                print(f"  Desde otro dispositivo de la red: http://{ip}:{server.server_port}/")
            print("  Cualquiera en esa red puede ver el resumen (nombres, wishlists y horas).")
            print(f"  Para cambiar ajustes desde otro dispositivo hace falta este código: {app.token}")
        ws = app.web_settings()
        if ws["auto_enabled"]:
            print(f"  Sync automático todos los días a las {ws['auto_time']} mientras esta web esté abierta.")
        threading.Thread(target=app.scheduler, daemon=True).start()
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            app.stop.set()
