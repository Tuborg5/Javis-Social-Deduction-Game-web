"""
Single-port local LAN HTTP + WebSocket server for Autonomous Game Master.

Serves:
  GET /              -> Mobile Player Controller (web/static/index.html)
  GET /tv            -> Public Town Square / Table Screen (web/static/tv.html)
  GET /static/<file> -> Static CSS/JS assets
  GET /qr.png        -> Live PNG QR code pointing to this server's LAN URL
  GET /api/info      -> Public server/room info JSON
  WS  /ws            -> Real-time bidirectional game state & actions

Zero spoilers:
  - Never prints secret roles to stdout/stderr.
  - TV clients strictly receive public_state() only.
  - Each player WebSocket strictly receives their own player_state(pid).
"""

from __future__ import annotations

import asyncio
import http
import inspect
import json
import mimetypes
import os
import random
import secrets
import string
from pathlib import Path
from typing import Any

import websockets

from web.botc_engine import MAX_PLAYERS as BOTC_MAX, MIN_PLAYERS as BOTC_MIN, BotcEngine
from web.bots import next_bot_name, run_bot_turns, trigger_bot_nomination
from web.javis_engine import MAX_PLAYERS as JAVIS_MAX, MIN_PLAYERS as JAVIS_MIN, JavisEngine
from web.lan import detect_lan_ip, make_qr_png

STATIC_DIR = Path(__file__).resolve().parent / "static"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


def _gen_room_code() -> str:
    # Avoid ambiguous letters I/O/L/0/1
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(4))


class GameRoom:
    """Manages lobby membership, game engine lifecycle, persistence, and WebSocket clients."""

    def __init__(
        self,
        *,
        lan_ip: str | None = None,
        port: int = 8000,
        public_url: str | None = None,
        state_file: str | Path | None = None,
        rng: random.Random | None = None,
        demo_mode: bool = False,
        demo_bots: int = 0,
    ):
        self.lan_ip = lan_ip or detect_lan_ip()
        self.port = port
        self.public_url: str | None = public_url.rstrip("/") if public_url else None
        self.state_file = Path(state_file) if state_file else None
        self.rng = rng
        self.demo_mode: bool = bool(demo_mode or demo_bots > 0)

        self.room_code: str = _gen_room_code()
        self.game_type: str = "botc"  # "botc" | "javis"
        self.config: dict[str, Any] = {
            "small_game_evil_info": False,
            "misregister_prob": 0.5,
        }

        # Lobby members (preserved across rounds so the same group can replay instantly)
        self.lobby_players: list[dict[str, Any]] = []  # [{id, name, token, is_bot?}]
        self.leader_id: str | None = None
        self.next_player_num: int = 1

        # Active engine (None when in lobby)
        self.engine: BotcEngine | JavisEngine | None = None

        # Live WebSocket connections
        # ws -> {"role": "tv" | "player", "player_id": str | None}
        self.clients: dict[Any, dict[str, Any]] = {}

        # Cache QR PNG bytes for current URL
        self._qr_cache_url: str = ""
        self._qr_cache_bytes: bytes = b""

        if self.state_file and self.state_file.exists():
            self._load()

        if demo_bots > 0 and not self.lobby_players and self.engine is None:
            for _ in range(min(demo_bots, BOTC_MAX - 1)):
                self.add_bot_player()

    @property
    def join_url(self) -> str:
        if self.public_url:
            return f"{self.public_url}/"
        return f"http://{self.lan_ip}:{self.port}/"

    @property
    def tv_url(self) -> str:
        if self.public_url:
            return f"{self.public_url}/tv"
        return f"http://{self.lan_ip}:{self.port}/tv"

    def set_public_url(self, url: str | None) -> None:
        self.public_url = url.rstrip("/") if url else None
        self._qr_cache_url = ""
        self._qr_cache_bytes = b""

    def qr_png(self) -> bytes:
        url = self.join_url
        if url != self._qr_cache_url or not self._qr_cache_bytes:
            self._qr_cache_url = url
            self._qr_cache_bytes = make_qr_png(url)
        return self._qr_cache_bytes

    def info_dict(self) -> dict[str, Any]:
        return {
            "url": self.join_url,
            "tv_url": self.tv_url,
            "local_tv_url": f"http://127.0.0.1:{self.port}/tv",
            "is_tunneled": bool(self.public_url),
            "lan_ip": self.lan_ip,
            "port": self.port,
            "room_code": self.room_code,
            "game_type": self.game_type,
            "phase": self.engine.phase if self.engine else "lobby",
            "player_count": len(self.lobby_players),
        }

    # ------------------------------------------------------------------
    # Persistence (atomic JSON write)
    # ------------------------------------------------------------------

    def _save(self) -> None:
        if not self.state_file:
            return
        payload = {
            "room_code": self.room_code,
            "game_type": self.game_type,
            "config": self.config,
            "lobby_players": self.lobby_players,
            "leader_id": self.leader_id,
            "next_player_num": self.next_player_num,
            "engine": self.engine.to_dict() if self.engine else None,
        }
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def _load(self) -> None:
        if not self.state_file or not self.state_file.exists():
            return
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.room_code = data.get("room_code", self.room_code)
            self.game_type = data.get("game_type", "botc")
            self.config.update(data.get("config", {}))
            self.lobby_players = data.get("lobby_players", [])
            self.leader_id = data.get("leader_id")
            self.next_player_num = data.get("next_player_num", len(self.lobby_players) + 1)
            eng_data = data.get("engine")
            if eng_data:
                if eng_data.get("game_type") == "botc":
                    self.engine = BotcEngine.from_dict(eng_data, rng=self.rng)
                elif eng_data.get("game_type") == "javis":
                    self.engine = JavisEngine.from_dict(eng_data, rng=self.rng)
        except Exception:
            # Corrupted state file should never prevent starting cleanly
            pass

    # ------------------------------------------------------------------
    # Player lookup & state payload builders
    # ------------------------------------------------------------------

    def find_by_token(self, token: str | None) -> dict[str, str] | None:
        if not token:
            return None
        for p in self.lobby_players:
            if secrets.compare_digest(p["token"], token):
                return p
        return None

    def connected_player_ids(self) -> set[str]:
        return {
            meta["player_id"]
            for meta in self.clients.values()
            if meta.get("role") == "player" and meta.get("player_id")
        }

    def bot_ids(self) -> set[str]:
        return {p["id"] for p in self.lobby_players if p.get("is_bot")}

    def add_bot_player(self) -> dict[str, Any]:
        if self.engine is not None:
            raise ValueError("Cannot add bots after game has started.")
        max_p = BOTC_MAX if self.game_type == "botc" else JAVIS_MAX
        if len(self.lobby_players) >= max_p:
            raise ValueError(f"Lobby is full (max {max_p} players).")
        pid = f"p{self.next_player_num}"
        self.next_player_num += 1
        name = next_bot_name({p["name"] for p in self.lobby_players})
        bot = {"id": pid, "name": name, "token": secrets.token_urlsafe(12), "is_bot": True}
        self.lobby_players.append(bot)
        return bot

    def remove_bot_player(self) -> None:
        if self.engine is not None:
            raise ValueError("Cannot remove bots after game has started.")
        for i in range(len(self.lobby_players) - 1, -1, -1):
            if self.lobby_players[i].get("is_bot"):
                self.lobby_players.pop(i)
                return
        raise ValueError("No bots to remove.")

    def room_public_payload(self) -> dict[str, Any]:
        connected = self.connected_player_ids()
        min_p = BOTC_MIN if self.game_type == "botc" else JAVIS_MIN
        max_p = BOTC_MAX if self.game_type == "botc" else JAVIS_MAX
        return {
            "room_code": self.room_code,
            "join_url": self.join_url,
            "tv_url": self.tv_url,
            "is_tunneled": bool(self.public_url),
            "demo_mode": self.demo_mode,
            "game_type": self.game_type,
            "config": dict(self.config),
            "in_game": self.engine is not None,
            "leader_id": self.leader_id,
            "min_players": min_p,
            "max_players": max_p,
            "lobby_players": [
                {
                    "id": p["id"],
                    "seat": idx + 1,
                    "name": p["name"],
                    "connected": True if p.get("is_bot") else (p["id"] in connected),
                    "is_bot": bool(p.get("is_bot")),
                    "is_leader": p["id"] == self.leader_id,
                }
                for idx, p in enumerate(self.lobby_players)
            ],
        }

    def state_for_client(self, meta: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "state",
            "room": self.room_public_payload(),
            "game": self.engine.public_state() if self.engine else None,
            "private": None,
            "my_id": meta.get("player_id"),
            "is_leader": meta.get("player_id") is not None and meta.get("player_id") == self.leader_id,
        }
        if meta.get("role") == "player" and meta.get("player_id") and self.engine:
            pid = meta["player_id"]
            if pid in self.engine.players:
                payload["private"] = self.engine.player_state(pid)
        return payload

    # ------------------------------------------------------------------
    # Message dispatcher
    # ------------------------------------------------------------------

    async def handle_message(self, ws: Any, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            await self._send(ws, {"type": "error", "message": "Invalid JSON."})
            return

        action = msg.get("type")
        meta = self.clients.setdefault(ws, {"role": "player", "player_id": None})

        try:
            if action == "hello":
                role = "tv" if msg.get("role") == "tv" else "player"
                meta["role"] = role
                meta["player_id"] = None
                if role == "player":
                    player = self.find_by_token(msg.get("token"))
                    if player:
                        meta["player_id"] = player["id"]
                await self._send(ws, self.state_for_client(meta))
                if meta["player_id"]:
                    await self.broadcast()
                return

            if action == "ping":
                await self._send(ws, {"type": "pong"})
                return

            if meta["role"] == "tv":
                raise ValueError("TV display is read-only.")

            if action == "join":
                await self._act_join(ws, meta, msg)
                return

            pid = meta.get("player_id")
            if not pid:
                raise ValueError("Join the room first.")

            if action == "leave":
                self._act_leave(ws, meta, pid)
            elif action == "set_config":
                self._require_leader(pid)
                self._act_set_config(msg)
            elif action == "shuffle_seats":
                self._require_leader(pid)
                self._act_shuffle_seats()
            elif action == "move_seat":
                self._require_leader(pid)
                self._act_move_seat(msg)
            elif action == "kick_player":
                self._require_leader(pid)
                self._act_kick_player(msg)
            elif action == "add_bot":
                self._require_leader(pid)
                if not self.demo_mode:
                    raise ValueError("Bots are only available in demo mode.")
                self.add_bot_player()
            elif action == "remove_bot":
                self._require_leader(pid)
                if not self.demo_mode:
                    raise ValueError("Bots are only available in demo mode.")
                self.remove_bot_player()
            elif action == "demo_bot_nominate":
                self._require_leader(pid)
                if not self.demo_mode or self.engine is None:
                    raise ValueError("Demo bot nomination is only available during a demo game.")
                if not trigger_bot_nomination(self.engine, self.bot_ids(), self.rng):
                    raise ValueError("No bot can nominate right now.")
            elif action == "start_game":
                self._require_leader(pid)
                self._act_start_game()
            elif action == "play_again":
                self._require_leader(pid)
                self._act_play_again()
            elif action == "abort_game":
                self._require_leader(pid)
                self._act_abort_game()
            else:
                self._dispatch_game_action(pid, action, msg)
                if self.demo_mode and self.engine is not None:
                    run_bot_turns(self.engine, self.bot_ids(), self.rng)

            self._save()
            await self.broadcast()
        except ValueError as exc:
            await self._send(ws, {"type": "error", "message": str(exc)})
        except Exception as exc:
            await self._send(ws, {"type": "error", "message": f"Server error: {exc}"})

    def _require_leader(self, pid: str) -> None:
        if pid != self.leader_id:
            raise ValueError("Only the room leader can do that.")

    async def _act_join(self, ws: Any, meta: dict[str, Any], msg: dict[str, Any]) -> None:
        if self.engine is not None:
            raise ValueError("A game is already in progress. Wait for the next round!")

        name = str(msg.get("name", "")).strip()
        if not name:
            raise ValueError("Please enter your name.")
        if len(name) > 20:
            name = name[:20]

        max_p = BOTC_MAX if self.game_type == "botc" else JAVIS_MAX
        if len(self.lobby_players) >= max_p:
            raise ValueError(f"Lobby is full (max {max_p} players).")

        if any(p["name"].lower() == name.lower() for p in self.lobby_players):
            raise ValueError("That name is already taken in this lobby.")

        pid = f"p{self.next_player_num}"
        self.next_player_num += 1
        token = secrets.token_urlsafe(18)
        entry = {"id": pid, "name": name, "token": token, "is_bot": False}
        # In demo mode, put the first real human at Seat 1 and make them Room Leader!
        if self.demo_mode and (self.leader_id is None or self.leader_id in self.bot_ids()):
            self.lobby_players.insert(0, entry)
            self.leader_id = pid
        else:
            self.lobby_players.append(entry)
            if self.leader_id is None:
                self.leader_id = pid

        meta["player_id"] = pid
        self._save()
        await self._send(ws, {"type": "joined", "player_id": pid, "token": token, "name": name})
        await self.broadcast()

    def _act_leave(self, ws: Any, meta: dict[str, Any], pid: str) -> None:
        if self.engine is not None:
            raise ValueError("Cannot leave after the game has started.")
        self.lobby_players = [p for p in self.lobby_players if p["id"] != pid]
        meta["player_id"] = None
        if self.leader_id == pid:
            humans = [p["id"] for p in self.lobby_players if not p.get("is_bot")]
            self.leader_id = humans[0] if humans else (self.lobby_players[0]["id"] if self.lobby_players else None)

    def _act_set_config(self, msg: dict[str, Any]) -> None:
        if self.engine is not None:
            raise ValueError("Cannot change settings after game has started.")
        if "game_type" in msg:
            gt = msg["game_type"]
            if gt not in ("botc", "javis"):
                raise ValueError("Unknown game type.")
            self.game_type = gt
        if "small_game_evil_info" in msg:
            self.config["small_game_evil_info"] = bool(msg["small_game_evil_info"])
        if "misregister_prob" in msg:
            prob = float(msg["misregister_prob"])
            self.config["misregister_prob"] = max(0.0, min(1.0, prob))

    def _act_shuffle_seats(self) -> None:
        if self.engine is not None:
            raise ValueError("Cannot shuffle seats mid-game.")
        rng = self.rng or random
        rng.shuffle(self.lobby_players)

    def _act_move_seat(self, msg: dict[str, Any]) -> None:
        if self.engine is not None:
            raise ValueError("Cannot reorder seats mid-game.")
        target_id = msg.get("player_id")
        direction = msg.get("direction")
        idx = next((i for i, p in enumerate(self.lobby_players) if p["id"] == target_id), None)
        if idx is None:
            raise ValueError("Player not found.")
        if direction == "up" and idx > 0:
            self.lobby_players[idx - 1], self.lobby_players[idx] = self.lobby_players[idx], self.lobby_players[idx - 1]
        elif direction == "down" and idx < len(self.lobby_players) - 1:
            self.lobby_players[idx + 1], self.lobby_players[idx] = self.lobby_players[idx], self.lobby_players[idx + 1]

    def _act_kick_player(self, msg: dict[str, Any]) -> None:
        if self.engine is not None:
            raise ValueError("Cannot kick players mid-game.")
        target_id = msg.get("player_id")
        if target_id == self.leader_id:
            raise ValueError("You cannot kick yourself.")
        self.lobby_players = [p for p in self.lobby_players if p["id"] != target_id]
        for cmeta in self.clients.values():
            if cmeta.get("player_id") == target_id:
                cmeta["player_id"] = None

    def _act_start_game(self) -> None:
        if self.engine is not None:
            raise ValueError("Game already running.")
        players = [(p["id"], p["name"]) for p in self.lobby_players]
        if self.game_type == "botc":
            self.engine = BotcEngine(
                players,
                small_game_evil_info=bool(self.config.get("small_game_evil_info", False)),
                misregister_prob=float(self.config.get("misregister_prob", 0.5)),
                rng=self.rng,
            )
        else:
            self.engine = JavisEngine(players, rng=self.rng)

        if self.demo_mode:
            run_bot_turns(self.engine, self.bot_ids(), self.rng)

    def _act_play_again(self) -> None:
        if self.engine is None or self.engine.phase != "game_over":
            raise ValueError("Game is not finished yet.")
        self.engine = None

    def _act_abort_game(self) -> None:
        if self.engine is None:
            raise ValueError("No running game.")
        self.engine = None

    def _dispatch_game_action(self, pid: str, action: str | None, msg: dict[str, Any]) -> None:
        if self.engine is None:
            raise ValueError("No game is currently running.")

        if isinstance(self.engine, BotcEngine):
            if action == "night_action":
                self.engine.submit_night_action(pid, msg.get("targets"))
            elif action == "ready_dawn":
                force = bool(msg.get("force", False))
                if force:
                    self._require_leader(pid)
                self.engine.ready_for_dawn(pid, force=force)
            elif action == "nominate":
                self.engine.nominate(pid, str(msg.get("target_id", "")))
            elif action == "vote":
                self.engine.cast_vote(pid, str(msg.get("choice", "")))
            elif action == "close_vote":
                if pid != self.leader_id and pid != self.engine.vote_nominator:
                    raise ValueError("Only the nominator or room leader can close the vote.")
                self.engine.close_vote()
            elif action == "claim_slayer":
                self.engine.claim_slayer(pid, str(msg.get("target_id", "")))
            elif action == "end_day_ready":
                force = bool(msg.get("force", False))
                if force:
                    self._require_leader(pid)
                self.engine.toggle_end_day_ready(pid, force=force)
            else:
                raise ValueError(f"Unknown action: {action}")
        else:
            # JavisEngine
            if action == "night_action":
                self.engine.submit_night_action(
                    pid,
                    msg.get("targets"),
                    mode=msg.get("mode"),
                    skip=bool(msg.get("skip", False)),
                )
            elif action == "ready_dawn":
                force = bool(msg.get("force", False))
                if force:
                    self._require_leader(pid)
                self.engine.ready_for_day(pid, force=force)
            elif action == "nominate":
                self.engine.nominate(pid, str(msg.get("target_id", "")))
            elif action == "trial_vote":
                self.engine.cast_trial_vote(pid, str(msg.get("verdict", "")))
            elif action == "close_trial":
                self._require_leader(pid)
                self.engine.close_trial()
            elif action == "reveal_mayor":
                self.engine.reveal_mayor(pid)
            elif action == "mafia_chat":
                self.engine.send_mafia_chat(pid, str(msg.get("text", "")))
            else:
                raise ValueError(f"Unknown action: {action}")

    # ------------------------------------------------------------------
    # WebSocket transport helpers
    # ------------------------------------------------------------------

    async def _send(self, ws: Any, payload: dict[str, Any]) -> None:
        try:
            await ws.send(json.dumps(payload))
        except Exception:
            pass

    async def broadcast(self) -> None:
        dead: list[Any] = []
        for ws, meta in list(self.clients.items()):
            try:
                await ws.send(json.dumps(self.state_for_client(meta)))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.pop(ws, None)

    async def handle_ws(self, ws: Any, _path: str | None = None) -> None:
        self.clients[ws] = {"role": "player", "player_id": None}
        try:
            async for raw in ws:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                await self.handle_message(ws, raw)
        except websockets.ConnectionClosed:
            pass
        finally:
            had_player = self.clients.pop(ws, {}).get("player_id")
            if had_player:
                await self.broadcast()

    # ------------------------------------------------------------------
    # HTTP GET Router (served on the same port as WebSockets!)
    # ------------------------------------------------------------------

    def handle_http_get(self, raw_path: str) -> tuple[http.HTTPStatus, list[tuple[str, str]], bytes] | None:
        """
        Return None to let WebSocket upgrade proceed on /ws,
        or (status, headers, body) for HTTP GET requests.
        """
        path = raw_path.split("?", 1)[0]
        if path == "/ws":
            return None

        if path == "/" or path == "/index.html":
            return self._serve_static_file("index.html")
        if path == "/tv" or path == "/tv.html":
            return self._serve_static_file("tv.html")
        if path == "/qr.png":
            body = self.qr_png()
            return (
                http.HTTPStatus.OK,
                [("Content-Type", "image/png"), ("Cache-Control", "no-cache")],
                body,
            )
        if path == "/api/info":
            body = json.dumps(self.info_dict()).encode("utf-8")
            return (
                http.HTTPStatus.OK,
                [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-cache")],
                body,
            )
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            # Strict sanitization: disallow slashes or dot-dot traversal
            if "/" in rel or "\\" in rel or ".." in rel or not rel:
                return (http.HTTPStatus.FORBIDDEN, [("Content-Type", "text/plain")], b"Forbidden")
            return self._serve_static_file(rel)

        return (http.HTTPStatus.NOT_FOUND, [("Content-Type", "text/plain")], b"Not Found")

    def _serve_static_file(self, filename: str) -> tuple[http.HTTPStatus, list[tuple[str, str]], bytes]:
        target = (STATIC_DIR / filename).resolve()
        if target.parent != STATIC_DIR.resolve() or not target.is_file():
            return (http.HTTPStatus.NOT_FOUND, [("Content-Type", "text/plain")], b"Not Found")
        ctype = CONTENT_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        body = target.read_bytes()
        return (
            http.HTTPStatus.OK,
            [("Content-Type", ctype), ("Cache-Control", "no-cache")],
            body,
        )


def _uses_modern_websockets_api() -> bool:
    """Detect websockets >= 13 new asyncio API vs legacy 10.x-12.x API."""
    sig = inspect.signature(websockets.serve)
    params = list(sig.parameters.keys())
    # Modern websockets.asyncio.server.serve uses `handler` as first param; legacy uses `ws_handler`
    return bool(params and params[0] == "handler")


async def start_server(
    room: GameRoom,
    *,
    host: str = "0.0.0.0",
    port: int | None = None,
):
    """Start the dual HTTP + WebSocket server and return the websockets server object."""
    bind_port = room.port if port is None else port

    if _uses_modern_websockets_api():
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        async def process_request_modern(connection: Any, request: Any):
            res = room.handle_http_get(request.path)
            if res is None:
                return None
            status, headers, body = res
            return Response(status.value, status.phrase, Headers(headers), body)

        async def ws_handler_modern(ws: Any):
            await room.handle_ws(ws)

        server = await websockets.serve(
            ws_handler_modern,
            host,
            bind_port,
            process_request=process_request_modern,
            ping_interval=20,
            ping_timeout=20,
        )
    else:
        async def process_request_legacy(path: str, request_headers: Any):
            return room.handle_http_get(path)

        async def ws_handler_legacy(ws: Any, path: str = "/ws"):
            await room.handle_ws(ws, path)

        server = await websockets.serve(
            ws_handler_legacy,
            host,
            bind_port,
            process_request=process_request_legacy,
            ping_interval=20,
            ping_timeout=20,
        )

    # Update room.port if bound to ephemeral port 0 (used in tests)
    if bind_port == 0 and server.sockets:
        room.port = server.sockets[0].getsockname()[1]

    return server
