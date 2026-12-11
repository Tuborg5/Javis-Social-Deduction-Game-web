"""
Single-port HTTP + WebSocket server for Jarvis Game Suite.

Serves:
  GET /              -> Player Login & Mobile Controller (4-letter room code required)
  GET /host          -> Host Gamemaster Control Panel (auto-auth on localhost, Host PIN on domain!)
  GET /tv            -> Public Town Square Display (auto-auth locally, Room Code/Host PIN on domain!)
  GET /static/<file> -> Static CSS/JS assets (RAM cached + gzip compressed)
  GET /qr.png        -> Live PNG QR code pointing to join URL (no secret room code inside)
  GET /api/info      -> Public server info JSON (never exposes room_code or host_pin externally)
  WS  /ws            -> Real-time bidirectional game state, private player DMs, and voting timers
"""

from __future__ import annotations

import asyncio
import gzip
import http
import inspect
import json
import mimetypes
import os
import random
import secrets
import time
from pathlib import Path
from typing import Any

import websockets

from web.botc_engine import (
    MAX_PLAYERS as BOTC_MAX,
    MIN_PLAYERS as BOTC_MIN,
    BotcEngine,
    botc_board_counts,
)
from web.botc_live_engine import BotcLiveEngine
from web.bots import next_bot_name, run_bot_turns, trigger_bot_nomination
from web.javis_engine import (
    MAX_PLAYERS as JAVIS_MAX,
    MIN_PLAYERS as JAVIS_MIN,
    JavisEngine,
    javis_board_counts,
)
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

PROXY_HEADER_NAMES = (
    "cf-connecting-ip",
    "cf-ray",
    "x-forwarded-for",
    "x-real-ip",
    "forwarded",
)

LOCALHOST_IPS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
COMPRESSIBLE_EXTENSIONS = {".html", ".css", ".js", ".json", ".svg"}

BOTC_AUTO_TYPES = {"botc": "tb", "botc_bmr": "bmr", "botc_snv": "snv"}
BOTC_LIVE_TYPES = {"botc_live": "tb", "botc_bmr_live": "bmr", "botc_snv_live": "snv"}
ALL_BOTC_TYPES = {**BOTC_AUTO_TYPES, **BOTC_LIVE_TYPES}
ALL_GAME_TYPES = set(ALL_BOTC_TYPES) | {"javis"}


def game_type_theme(game_type: str) -> str:
    return ALL_BOTC_TYPES.get(game_type, "javis")


def _dumps(obj: Any) -> str:
    """Compact JSON serialization (smaller WebSocket frames & faster disk saves)."""
    return json.dumps(obj, separators=(",", ":"))


def _gen_room_code() -> str:
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(4))


def _gen_host_pin() -> str:
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _has_proxy_headers(headers: Any) -> bool:
    if not headers:
        return False
    for name in PROXY_HEADER_NAMES:
        try:
            if headers.get(name):
                return True
        except Exception:
            pass
    return False


def _extract_remote_ip(remote_address: Any) -> str:
    if isinstance(remote_address, tuple) and remote_address:
        return str(remote_address[0])
    return str(remote_address or "")


def is_direct_localhost(remote_address: Any, headers: Any) -> bool:
    ip = _extract_remote_ip(remote_address)
    return ip in LOCALHOST_IPS and not _has_proxy_headers(headers)


def _ws_headers(ws: Any) -> Any:
    if hasattr(ws, "request_headers"):
        return ws.request_headers
    req = getattr(ws, "request", None)
    if req is not None and hasattr(req, "headers"):
        return req.headers
    return None


class GameRoom:
    """Manages room code login, domain Host PIN auth, game lifecycle, private DMs, vote timer, and WS clients."""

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
        require_room_code: bool | None = None,
        host_pin: str | None = None,
    ):
        self.lan_ip = lan_ip or detect_lan_ip()
        self.port = port
        self.public_url: str | None = public_url.rstrip("/") if public_url else None
        self.state_file = Path(state_file) if state_file else None
        self.rng = rng
        self.demo_mode: bool = bool(demo_mode or demo_bots > 0)
        self.require_room_code: bool = (not self.demo_mode) if require_room_code is None else bool(require_room_code)

        self.room_code: str = _gen_room_code()
        self.host_pin: str = (host_pin.strip().upper() if host_pin else _gen_host_pin())
        self.host_session_token: str = secrets.token_urlsafe(24)

        self.game_type: str = "botc"  # "botc" | "botc_live" | "javis"
        self.config: dict[str, Any] = {
            "small_game_evil_info": False,
            "misregister_prob": 0.5,
            "vote_timer_seconds": 45,  # 0 = Off
        }

        self.lobby_players: list[dict[str, Any]] = []  # [{id, name, token, is_bot?}]
        self.leader_id: str | None = None              # Used only in demo_mode
        self.next_player_num: int = 1

        self.engine: BotcEngine | BotcLiveEngine | JavisEngine | None = None

        # Private 1-on-1 player chats (key: "p1|p2" sorted)
        self.private_chats: dict[str, list[dict[str, Any]]] = {}
        self._next_chat_id: int = 1

        # Active voting timer state
        self.vote_deadline: float | None = None
        self.vote_duration: int = 0
        self._vote_timer_key: str | None = None
        self._vote_timer_task: asyncio.Task | None = None

        # Live WebSocket connections
        # ws -> {"role", "player_id", "is_local_host", "is_proxied", "host_authed", "tv_authed"}
        self.clients: dict[Any, dict[str, Any]] = {}

        # Caches
        self._qr_cache_url: str = ""
        self._qr_cache_bytes: bytes = b""
        self._static_cache: dict[str, tuple[int, str, bytes, bytes | None]] = {}

        if self.state_file and self.state_file.exists():
            self._load()
            if host_pin:
                self.host_pin = host_pin.strip().upper()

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
        return f"http://127.0.0.1:{self.port}/tv"

    @property
    def host_url(self) -> str:
        if self.public_url:
            return f"{self.public_url}/host"
        return f"http://127.0.0.1:{self.port}/host"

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

    def info_dict(self, *, include_code: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "url": self.join_url,
            "is_tunneled": bool(self.public_url),
            "requires_code": self.require_room_code,
            "demo_mode": self.demo_mode,
            "game_type": self.game_type,
            "phase": self.engine.phase if self.engine else "lobby",
        }
        if include_code:
            data["room_code"] = self.room_code
            data["host_url"] = self.host_url
            data["tv_url"] = self.tv_url
            data["lan_ip"] = self.lan_ip
            data["port"] = self.port
            data["player_count"] = len(self.lobby_players)
        return data

    def shutdown(self) -> None:
        self._cancel_vote_timer()

    # ------------------------------------------------------------------
    # Persistence (atomic compact JSON write)
    # ------------------------------------------------------------------

    def _save(self) -> None:
        if not self.state_file:
            return
        payload = {
            "room_code": self.room_code,
            "host_pin": self.host_pin,
            "host_session_token": self.host_session_token,
            "game_type": self.game_type,
            "config": self.config,
            "lobby_players": self.lobby_players,
            "leader_id": self.leader_id,
            "next_player_num": self.next_player_num,
            "private_chats": self.private_chats,
            "next_chat_id": self._next_chat_id,
            "engine": self.engine.to_dict() if self.engine else None,
        }
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(_dumps(payload), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def _load(self) -> None:
        if not self.state_file or not self.state_file.exists():
            return
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.room_code = data.get("room_code", self.room_code)
            self.host_pin = data.get("host_pin", self.host_pin)
            self.host_session_token = data.get("host_session_token", self.host_session_token)
            self.game_type = data.get("game_type", "botc")
            self.config.update(data.get("config", {}))
            self.lobby_players = data.get("lobby_players", [])
            self.leader_id = data.get("leader_id")
            self.next_player_num = data.get("next_player_num", len(self.lobby_players) + 1)
            self.private_chats = data.get("private_chats", {})
            self._next_chat_id = data.get("next_chat_id", 1)
            eng_data = data.get("engine")
            if eng_data:
                egt = eng_data.get("game_type")
                if egt in BOTC_AUTO_TYPES:
                    self.engine = BotcEngine.from_dict(eng_data, rng=self.rng)
                elif egt in BOTC_LIVE_TYPES:
                    self.engine = BotcLiveEngine.from_dict(eng_data, rng=self.rng)
                elif egt == "javis":
                    self.engine = JavisEngine.from_dict(eng_data, rng=self.rng)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Voting Timer Management
    # ------------------------------------------------------------------

    def _active_vote_key(self) -> str | None:
        if self.engine is None:
            return None
        if isinstance(self.engine, BotcEngine) and self.engine.phase == "day_vote" and self.engine.vote_on:
            return f"botc:{self.engine.day}:{self.engine.vote_on}"
        if isinstance(self.engine, JavisEngine) and self.engine.phase == "day_trial" and self.engine.on_trial:
            return f"javis:{self.engine.day}:{self.engine.on_trial}:{self.engine.trials_today}"
        return None

    def _cancel_vote_timer(self) -> None:
        if self._vote_timer_task is not None and not self._vote_timer_task.done():
            try:
                if self._vote_timer_task is not asyncio.current_task():
                    self._vote_timer_task.cancel()
            except RuntimeError:
                self._vote_timer_task.cancel()
        self._vote_timer_task = None
        self.vote_deadline = None
        self.vote_duration = 0
        self._vote_timer_key = None

    def _schedule_vote_timer_task(self, key: str, delay: float) -> None:
        if self._vote_timer_task is not None and not self._vote_timer_task.done():
            self._vote_timer_task.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _expire() -> None:
            try:
                await asyncio.sleep(max(0.05, delay))
                if self._active_vote_key() != key or self.engine is None:
                    return
                if isinstance(self.engine, BotcEngine) and self.engine.phase == "day_vote":
                    self.engine.close_vote()
                elif isinstance(self.engine, JavisEngine) and self.engine.phase == "day_trial":
                    self.engine.close_trial()
                if self.bot_ids():
                    run_bot_turns(self.engine, self.bot_ids(), self.rng)
                self._cancel_vote_timer()
                self._save()
                await self.broadcast()
            except asyncio.CancelledError:
                pass
            except Exception:
                self._cancel_vote_timer()

        self._vote_timer_task = loop.create_task(_expire())

    def _sync_vote_timer(self) -> None:
        key = self._active_vote_key()
        if key is None:
            if self._vote_timer_key is not None or self.vote_deadline is not None:
                self._cancel_vote_timer()
            return
        if key == self._vote_timer_key:
            return

        secs = int(self.config.get("vote_timer_seconds", 0) or 0)
        if secs <= 0:
            self._cancel_vote_timer()
            self._vote_timer_key = key
            return

        self._vote_timer_key = key
        self.vote_duration = secs
        self.vote_deadline = time.time() + secs
        self._schedule_vote_timer_task(key, secs)

    def _extend_vote_timer(self, extra_seconds: int = 15) -> None:
        key = self._active_vote_key()
        if key is None:
            raise ValueError("No active vote or trial to extend.")
        extra = max(5, min(120, int(extra_seconds)))
        now = time.time()
        base = self.vote_deadline if (self.vote_deadline and self.vote_deadline > now) else now
        self.vote_deadline = base + extra
        self.vote_duration = max(self.vote_duration, int(round(self.vote_deadline - now)))
        self._vote_timer_key = key
        self._schedule_vote_timer_task(key, self.vote_deadline - now)

    def _vote_timer_payload(self) -> dict[str, Any] | None:
        if self.vote_deadline is None or self._active_vote_key() is None:
            return None
        now = time.time()
        return {
            "deadline": self.vote_deadline,
            "duration": self.vote_duration,
            "remaining_seconds": max(0, int(round(self.vote_deadline - now))),
            "server_now": now,
        }

    # ------------------------------------------------------------------
    # Private Player-to-Player Chat
    # ------------------------------------------------------------------

    @staticmethod
    def _chat_pair_key(a: str, b: str) -> str:
        return "|".join(sorted((a, b)))

    def _send_private_chat(self, sender_id: str, target_id: str, text: str) -> None:
        if self.engine is None:
            raise ValueError("Private chat is available once the game starts.")
        if sender_id not in self.engine.players or target_id not in self.engine.players:
            raise ValueError("Unknown player.")
        if sender_id == target_id:
            raise ValueError("You cannot message yourself.")
        if self.engine.phase.startswith("night"):
            raise ValueError("Private whispers are only open during the Day!")

        if isinstance(self.engine, JavisEngine):
            if self.engine.phase in ("day_nominations", "day_trial") and sender_id == self.engine.blackmailed_id:
                raise ValueError("You are blackmailed and cannot send messages today!")
            if sender_id not in self.engine.alive and target_id in self.engine.alive:
                raise ValueError("Dead players cannot message living players in Town of Javis.")

        clean = text.strip()[:300]
        if not clean:
            return

        key = self._chat_pair_key(sender_id, target_id)
        msgs = self.private_chats.setdefault(key, [])
        msgs.append({
            "id": self._next_chat_id,
            "from": sender_id,
            "to": target_id,
            "text": clean,
            "ts": round(time.time(), 1),
        })
        self._next_chat_id += 1
        if len(msgs) > 80:
            self.private_chats[key] = msgs[-80:]

    def _chats_for_player(self, pid: str) -> dict[str, list[dict[str, Any]]]:
        """Return {other_player_id: [messages]} strictly for threads involving pid."""
        out: dict[str, list[dict[str, Any]]] = {}
        for key, msgs in self.private_chats.items():
            a, b = key.split("|", 1)
            if a == pid:
                out[b] = msgs
            elif b == pid:
                out[a] = msgs
        return out

    # ------------------------------------------------------------------
    # Player & Bot helpers
    # ------------------------------------------------------------------

    def find_by_token(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        for p in self.lobby_players:
            if secrets.compare_digest(str(p.get("token", "")), token):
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
        max_p = BOTC_MAX if self.game_type in ALL_BOTC_TYPES else JAVIS_MAX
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

    def _current_lobby_board(self) -> dict[str, Any] | None:
        n = len(self.lobby_players)
        if self.game_type in ALL_BOTC_TYPES:
            return botc_board_counts(n, script=ALL_BOTC_TYPES[self.game_type])
        return javis_board_counts(n)

    def room_public_payload(self, *, include_code: bool = False) -> dict[str, Any]:
        connected = self.connected_player_ids()
        min_p = BOTC_MIN if self.game_type in ALL_BOTC_TYPES else JAVIS_MIN
        max_p = BOTC_MAX if self.game_type in ALL_BOTC_TYPES else JAVIS_MAX
        payload: dict[str, Any] = {
            "join_url": self.join_url,
            "is_tunneled": bool(self.public_url),
            "requires_code": self.require_room_code,
            "demo_mode": self.demo_mode,
            "host_controlled": not self.demo_mode,
            "game_type": self.game_type,
            "script": ALL_BOTC_TYPES.get(self.game_type),
            "theme": game_type_theme(self.game_type),
            "config": dict(self.config),
            "board": self._current_lobby_board(),
            "in_game": self.engine is not None,
            "leader_id": self.leader_id if self.demo_mode else None,
            "min_players": min_p,
            "max_players": max_p,
            "lobby_players": [
                {
                    "id": p["id"],
                    "seat": idx + 1,
                    "name": p["name"],
                    "connected": True if p.get("is_bot") else (p["id"] in connected),
                    "is_bot": bool(p.get("is_bot")),
                    "is_leader": self.demo_mode and p["id"] == self.leader_id,
                }
                for idx, p in enumerate(self.lobby_players)
            ],
        }
        if include_code:
            payload["room_code"] = self.room_code
            payload["tv_url"] = self.tv_url
            payload["host_url"] = self.host_url
        return payload

    def _build_broadcast_snapshot(self) -> dict[str, Any]:
        has_host = any(
            m.get("role") == "host" and m.get("host_authed")
            for m in self.clients.values()
        )
        room_full = self.room_public_payload(include_code=True)
        game_pub = self.engine.public_state() if self.engine else None
        if game_pub is not None:
            game_pub["vote_timer"] = self._vote_timer_payload()
        gm_pub = self.engine.gm_state() if (self.engine and has_host) else None
        locked_room: dict[str, Any] = {
            "join_url": self.join_url,
            "in_game": self.engine is not None,
            "requires_code": self.require_room_code,
            "demo_mode": self.demo_mode,
            "game_type": self.game_type,
            "script": ALL_BOTC_TYPES.get(self.game_type),
            "theme": game_type_theme(self.game_type),
        }
        if self.demo_mode:
            locked_room["room_code"] = self.room_code
            locked_room["lobby_players"] = room_full["lobby_players"]
        return {
            "room_full": room_full,
            "locked_room": locked_room,
            "game_pub": game_pub,
            "gm_pub": gm_pub,
        }

    def state_for_client(self, meta: dict[str, Any], *, snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        role = meta.get("role", "player")
        pid = meta.get("player_id")
        snap = snapshot or self._build_broadcast_snapshot()

        # 1. Host Console (localhost auto-authed OR Host PIN verified on domain!)
        if role == "host":
            if not meta.get("host_authed"):
                return {
                    "type": "host_auth_required",
                    "join_url": self.join_url,
                }
            return {
                "type": "state",
                "locked": False,
                "is_host": True,
                "is_leader": True,
                "my_id": None,
                "room": snap["room_full"],
                "host_pin": self.host_pin,
                "game": snap["game_pub"],
                "gm": snap["gm_pub"] if snap["gm_pub"] is not None else (self.engine.gm_state() if self.engine else None),
                "private": None,
            }

        # 2. TV Display (local auto-authed OR Room Code / Host PIN verified on domain!)
        if role == "tv":
            if not meta.get("tv_authed"):
                return {
                    "type": "tv_auth_required",
                    "join_url": self.join_url,
                }
            return {
                "type": "state",
                "locked": False,
                "is_host": False,
                "is_leader": False,
                "my_id": None,
                "room": snap["room_full"],
                "game": snap["game_pub"],
                "gm": None,
                "private": None,
            }

        # 3. Unauthenticated Player -> LOCKED Login Screen
        if not pid:
            return {
                "type": "state",
                "locked": True,
                "is_host": False,
                "is_leader": False,
                "my_id": None,
                "room": snap["locked_room"],
                "game": None,
                "gm": None,
                "private": None,
            }

        # 4. Authenticated Player
        is_demo_leader = self.demo_mode and pid == self.leader_id
        payload: dict[str, Any] = {
            "type": "state",
            "locked": False,
            "is_host": False,
            "is_leader": is_demo_leader,
            "my_id": pid,
            "room": snap["room_full"],
            "game": snap["game_pub"],
            "gm": None,
            "private": None,
        }
        if self.engine and pid in self.engine.players:
            priv = self.engine.player_state(pid)
            priv["private_chats"] = self._chats_for_player(pid)
            priv["can_private_chat"] = (
                not self.engine.phase.startswith("night")
                and not (
                    isinstance(self.engine, JavisEngine)
                    and self.engine.phase in ("day_nominations", "day_trial")
                    and pid == self.engine.blackmailed_id
                )
            )
            payload["private"] = priv
        return payload

    # ------------------------------------------------------------------
    # Authority Checks
    # ------------------------------------------------------------------

    def _has_admin_authority(self, meta: dict[str, Any]) -> bool:
        if meta.get("role") == "host" and meta.get("host_authed"):
            return True
        if self.demo_mode and meta.get("player_id") and meta.get("player_id") == self.leader_id:
            return True
        return False

    def _require_admin(self, meta: dict[str, Any]) -> None:
        if not self._has_admin_authority(meta):
            raise ValueError("Only the Host can do that.")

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
        meta = self.clients.setdefault(
            ws,
            {
                "role": "player",
                "player_id": None,
                "is_local_host": False,
                "is_proxied": True,
                "host_authed": False,
                "tv_authed": False,
            },
        )

        try:
            if action == "hello":
                requested = msg.get("role", "player")
                if requested == "host":
                    meta["role"] = "host"
                    meta["player_id"] = None
                    token_ok = bool(
                        msg.get("host_token")
                        and secrets.compare_digest(str(msg.get("host_token")), self.host_session_token)
                    )
                    meta["host_authed"] = bool(meta.get("is_local_host") or token_ok)
                elif requested == "tv":
                    meta["role"] = "tv"
                    meta["player_id"] = None
                    token_ok = bool(
                        msg.get("host_token")
                        and secrets.compare_digest(str(msg.get("host_token")), self.host_session_token)
                    )
                    code = str(msg.get("code", "")).strip().upper()
                    code_ok = bool(code) and (
                        secrets.compare_digest(code, self.room_code)
                        or secrets.compare_digest(code, self.host_pin)
                    )
                    meta["tv_authed"] = bool((not meta.get("is_proxied")) or token_ok or code_ok)
                else:
                    meta["role"] = "player"
                    meta["player_id"] = None
                    player = self.find_by_token(msg.get("token"))
                    if player:
                        meta["player_id"] = player["id"]
                await self._send(ws, self.state_for_client(meta))
                if meta["player_id"]:
                    await self.broadcast()
                return

            if action == "host_login":
                meta["role"] = "host"
                meta["player_id"] = None
                pin = str(msg.get("pin", "")).strip().upper()
                if not pin or not secrets.compare_digest(pin, self.host_pin):
                    raise ValueError("Invalid Host PIN. Check your server terminal!")
                meta["host_authed"] = True
                await self._send(ws, {"type": "host_authed", "host_token": self.host_session_token})
                await self._send(ws, self.state_for_client(meta))
                return

            if action == "tv_login":
                meta["role"] = "tv"
                meta["player_id"] = None
                code = str(msg.get("code", "")).strip().upper()
                if not code or not (
                    secrets.compare_digest(code, self.room_code)
                    or secrets.compare_digest(code, self.host_pin)
                ):
                    raise ValueError("Invalid Room Code or Host PIN.")
                meta["tv_authed"] = True
                await self._send(ws, {"type": "tv_authed"})
                await self._send(ws, self.state_for_client(meta))
                return

            if action == "ping":
                await self._send(ws, {"type": "pong"})
                return

            if meta["role"] == "tv":
                raise ValueError("TV display is read-only.")

            if action == "join":
                if meta["role"] == "host":
                    raise ValueError("Use the player page to join as a player.")
                await self._act_join(ws, meta, msg)
                return

            if action in (
                "set_config",
                "shuffle_seats",
                "move_seat",
                "kick_player",
                "add_bot",
                "remove_bot",
                "demo_bot_nominate",
                "start_game",
                "play_again",
                "abort_game",
                "regenerate_code",
                "reset_room",
                "gm_force_resolve_night",
                "gm_force_dawn",
                "gm_close_vote",
                "gm_close_trial",
                "gm_extend_vote_timer",
                "gm_end_day",
                "gm_skip_day",
                "gm_kill",
                "gm_revive",
                "gm_announce",
                "gm_whisper",
                "gm_end_game",
                "gm_live_toggle_wake",
                "gm_live_queue_death",
                "gm_live_start_day",
                "gm_live_start_night",
                "gm_live_start_vote",
                "gm_live_toggle_vote",
                "gm_live_finish_vote",
                "gm_live_cancel_vote",
                "gm_live_set_block",
                "gm_live_execute",
                "gm_live_toggle_ghost_vote",
                "gm_live_toggle_token",
                "gm_live_change_role",
                "gm_live_log_event",
                "gm_live_delete_log",
                "gm_live_send_grimoire",
                "gm_live_send_evil_info",
            ):
                self._require_admin(meta)
                self._dispatch_admin_action(action, msg)
                self._sync_vote_timer()
                self._save()
                await self.broadcast()
                return

            pid = meta.get("player_id")
            if not pid:
                raise ValueError("Please log in with the 4-letter room code first.")

            if action == "leave":
                self._act_leave(ws, meta, pid)
            elif action == "private_chat":
                self._send_private_chat(pid, str(msg.get("target_id", "")), str(msg.get("text", "")))
            else:
                self._dispatch_player_game_action(meta, pid, action, msg)
                if self.demo_mode and self.engine is not None:
                    run_bot_turns(self.engine, self.bot_ids(), self.rng)

            self._sync_vote_timer()
            self._save()
            await self.broadcast()
        except ValueError as exc:
            await self._send(ws, {"type": "error", "message": str(exc)})
        except Exception as exc:
            await self._send(ws, {"type": "error", "message": f"Server error: {exc}"})

    # ------------------------------------------------------------------
    # Lobby & Host Admin Actions
    # ------------------------------------------------------------------

    async def _act_join(self, ws: Any, meta: dict[str, Any], msg: dict[str, Any]) -> None:
        if self.engine is not None:
            raise ValueError("A game is already in progress. Ask the Host when the next round opens!")

        if self.require_room_code:
            code = str(msg.get("code", "")).strip().upper()
            if not secrets.compare_digest(code, self.room_code):
                raise ValueError("Invalid 4-letter room code. Check the Host screen!")

        name = str(msg.get("name", "")).strip()
        if not name:
            raise ValueError("Please enter your name.")
        if len(name) > 20:
            name = name[:20]

        max_p = BOTC_MAX if self.game_type in ALL_BOTC_TYPES else JAVIS_MAX
        if len(self.lobby_players) >= max_p:
            raise ValueError(f"Lobby is full (max {max_p} players).")

        if any(p["name"].lower() == name.lower() for p in self.lobby_players):
            raise ValueError("That name is already taken in this lobby.")

        pid = f"p{self.next_player_num}"
        self.next_player_num += 1
        token = secrets.token_urlsafe(18)
        entry = {"id": pid, "name": name, "token": token, "is_bot": False}

        if self.demo_mode and (self.leader_id is None or self.leader_id in self.bot_ids()):
            self.lobby_players.insert(0, entry)
            self.leader_id = pid
        else:
            self.lobby_players.append(entry)
            if self.leader_id is None:
                self.leader_id = pid

        meta["player_id"] = pid
        self._save()
        await self._send(ws, {"type": "joined", "player_id": pid, "token": token, "name": name, "room_code": self.room_code})
        await self.broadcast()

    def _act_leave(self, ws: Any, meta: dict[str, Any], pid: str) -> None:
        if self.engine is not None:
            raise ValueError("Cannot leave after the game has started.")
        self.lobby_players = [p for p in self.lobby_players if p["id"] != pid]
        meta["player_id"] = None
        if self.leader_id == pid:
            humans = [p["id"] for p in self.lobby_players if not p.get("is_bot")]
            self.leader_id = humans[0] if humans else (self.lobby_players[0]["id"] if self.lobby_players else None)

    def _dispatch_admin_action(self, action: str, msg: dict[str, Any]) -> None:
        if action == "set_config":
            if "vote_timer_seconds" in msg:
                vt = int(msg["vote_timer_seconds"])
                self.config["vote_timer_seconds"] = max(0, min(600, vt))
                # Allow updating vote timer even mid-game (applies to next vote)
                if len(msg) == 2 and "type" in msg:
                    return
            if self.engine is not None:
                raise ValueError("Cannot change game mode settings after game has started.")
            if "game_type" in msg:
                gt = msg["game_type"]
                if gt not in ALL_GAME_TYPES:
                    raise ValueError("Unknown game type.")
                self.game_type = gt
            if "small_game_evil_info" in msg:
                self.config["small_game_evil_info"] = bool(msg["small_game_evil_info"])
            if "misregister_prob" in msg:
                prob = float(msg["misregister_prob"])
                self.config["misregister_prob"] = max(0.0, min(1.0, prob))

        elif action == "shuffle_seats":
            if self.engine is not None:
                raise ValueError("Cannot shuffle seats mid-game.")
            (self.rng or random).shuffle(self.lobby_players)

        elif action == "move_seat":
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

        elif action == "kick_player":
            if self.engine is not None:
                raise ValueError("Cannot kick players mid-game.")
            target_id = msg.get("player_id")
            self.lobby_players = [p for p in self.lobby_players if p["id"] != target_id]
            for cmeta in self.clients.values():
                if cmeta.get("player_id") == target_id:
                    cmeta["player_id"] = None

        elif action == "add_bot":
            self.add_bot_player()

        elif action == "remove_bot":
            self.remove_bot_player()

        elif action == "demo_bot_nominate":
            if self.engine is None:
                raise ValueError("No running game.")
            if not trigger_bot_nomination(self.engine, self.bot_ids(), self.rng):
                raise ValueError("No bot can nominate right now.")

        elif action == "regenerate_code":
            self.room_code = _gen_room_code()

        elif action == "reset_room":
            self._cancel_vote_timer()
            self.engine = None
            self.private_chats = {}
            self.lobby_players = []
            self.leader_id = None
            self.room_code = _gen_room_code()
            for cmeta in self.clients.values():
                if cmeta.get("role") == "player":
                    cmeta["player_id"] = None

        elif action == "start_game":
            if self.engine is not None:
                raise ValueError("Game already running.")
            self.private_chats = {}
            players = [(p["id"], p["name"]) for p in self.lobby_players]
            if self.game_type in BOTC_AUTO_TYPES:
                self.engine = BotcEngine(
                    players,
                    script=BOTC_AUTO_TYPES[self.game_type],
                    small_game_evil_info=bool(self.config.get("small_game_evil_info", False)),
                    misregister_prob=float(self.config.get("misregister_prob", 0.5)),
                    rng=self.rng,
                )
            elif self.game_type in BOTC_LIVE_TYPES:
                self.engine = BotcLiveEngine(
                    players,
                    script=BOTC_LIVE_TYPES[self.game_type],
                    small_game_evil_info=bool(self.config.get("small_game_evil_info", False)),
                    rng=self.rng,
                )
            else:
                self.engine = JavisEngine(players, rng=self.rng)
            if self.demo_mode or self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "play_again":
            if self.engine is None or self.engine.phase != "game_over":
                raise ValueError("Game is not finished yet.")
            self._cancel_vote_timer()
            self.private_chats = {}
            self.engine = None

        elif action == "abort_game":
            if self.engine is None:
                raise ValueError("No running game.")
            self._cancel_vote_timer()
            self.private_chats = {}
            self.engine = None

        elif action == "gm_force_resolve_night":
            if self.engine is None:
                raise ValueError("No running game.")
            self.engine.gm_force_resolve_night()
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_force_dawn":
            if self.engine is None:
                raise ValueError("No running game.")
            if isinstance(self.engine, BotcEngine):
                self.engine.ready_for_dawn("host", force=True)
            else:
                self.engine.ready_for_day("host", force=True)
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_close_vote":
            if not isinstance(self.engine, BotcEngine):
                raise ValueError("Only applies to Blood on the Clocktower votes.")
            self.engine.close_vote()
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_close_trial":
            if not isinstance(self.engine, JavisEngine):
                raise ValueError("Only applies to Town of Javis trials.")
            self.engine.close_trial()
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_extend_vote_timer":
            self._extend_vote_timer(int(msg.get("seconds", 15)))

        elif action == "gm_end_day":
            if not isinstance(self.engine, BotcEngine):
                raise ValueError("Only applies to Blood on the Clocktower.")
            self.engine.toggle_end_day_ready("host", force=True)
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_skip_day":
            if not isinstance(self.engine, JavisEngine):
                raise ValueError("Only applies to Town of Javis.")
            self.engine.gm_skip_day()
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_kill":
            if self.engine is None:
                raise ValueError("No running game.")
            self.engine.gm_kill(str(msg.get("target_id", "")))
            if self.bot_ids():
                run_bot_turns(self.engine, self.bot_ids(), self.rng)

        elif action == "gm_revive":
            if self.engine is None:
                raise ValueError("No running game.")
            self.engine.gm_revive(str(msg.get("target_id", "")))

        elif action == "gm_announce":
            if self.engine is None:
                raise ValueError("No running game.")
            self.engine.gm_announce(str(msg.get("text", "")))

        elif action == "gm_whisper":
            if self.engine is None:
                raise ValueError("No running game.")
            self.engine.gm_whisper(str(msg.get("target_id", "")), str(msg.get("text", "")))

        elif action == "gm_end_game":
            if self.engine is None:
                raise ValueError("No running game.")
            self.engine.gm_end_game(str(msg.get("winner", "")), msg.get("reason"))

        elif action.startswith("gm_live_"):
            if not isinstance(self.engine, BotcLiveEngine):
                raise ValueError("This control is only available in Live Storyteller mode.")
            if action == "gm_live_toggle_wake":
                self.engine.gm_toggle_wake_step(str(msg.get("step_id", "")))
            elif action == "gm_live_queue_death":
                self.engine.gm_queue_night_death(str(msg.get("target_id", "")))
            elif action == "gm_live_start_day":
                self.engine.gm_start_day()
            elif action == "gm_live_start_night":
                self.engine.gm_start_night(execute_block=bool(msg.get("execute_block", False)))
            elif action == "gm_live_start_vote":
                nominee_id = str(msg.get("nominee_id", ""))
                nominator_id = msg.get("nominator_id")
                self.engine.gm_start_manual_vote(nominee_id, str(nominator_id) if nominator_id else None)
            elif action == "gm_live_toggle_vote":
                self.engine.gm_toggle_manual_vote(str(msg.get("target_id", "")))
            elif action == "gm_live_finish_vote":
                raw_override = msg.get("override_votes")
                override = int(raw_override) if raw_override not in (None, "") else None
                self.engine.gm_finish_manual_vote(override_votes=override)
            elif action == "gm_live_cancel_vote":
                self.engine.gm_cancel_manual_vote()
            elif action == "gm_live_set_block":
                tid = msg.get("target_id")
                self.engine.gm_set_block(str(tid) if tid else None, int(msg.get("votes", 0) or 0))
            elif action == "gm_live_execute":
                self.engine.gm_execute(str(msg.get("target_id", "")))
            elif action == "gm_live_toggle_ghost_vote":
                self.engine.gm_toggle_ghost_vote(str(msg.get("target_id", "")))
            elif action == "gm_live_toggle_token":
                self.engine.gm_toggle_token(str(msg.get("target_id", "")), str(msg.get("token", "")))
            elif action == "gm_live_change_role":
                self.engine.gm_change_role(
                    str(msg.get("target_id", "")),
                    str(msg.get("role", "")),
                    notify_player=bool(msg.get("notify_player", True)),
                )
            elif action == "gm_live_log_event":
                self.engine.gm_log_event(
                    str(msg.get("text", "")),
                    kind=str(msg.get("kind", "note")),
                    public=bool(msg.get("public", False)),
                    actor_id=msg.get("actor_id") or None,
                    target_id=msg.get("target_id") or None,
                    tag=msg.get("tag") or None,
                )
            elif action == "gm_live_delete_log":
                self.engine.gm_delete_log(int(msg.get("log_id", 0)))
            elif action == "gm_live_send_grimoire":
                self.engine.gm_send_grimoire(str(msg.get("target_id", "")))
            elif action == "gm_live_send_evil_info":
                self.engine.gm_send_evil_info()

    def _dispatch_player_game_action(self, meta: dict[str, Any], pid: str, action: str | None, msg: dict[str, Any]) -> None:
        if self.engine is None:
            raise ValueError("No game is currently running.")

        if isinstance(self.engine, BotcLiveEngine):
            raise ValueError("In Live Storyteller mode, night actions and votes are handled in person by the Storyteller.")

        if isinstance(self.engine, BotcEngine):
            if action == "night_action":
                self.engine.submit_night_action(
                    pid,
                    msg.get("targets"),
                    role=msg.get("role"),
                    skip=bool(msg.get("skip", False)),
                )
            elif action == "ready_dawn":
                force = bool(msg.get("force", False))
                if force:
                    self._require_admin(meta)
                self.engine.ready_for_dawn(pid, force=force)
            elif action == "nominate":
                self.engine.nominate(pid, str(msg.get("target_id", "")))
            elif action == "vote":
                self.engine.cast_vote(pid, str(msg.get("choice", "")))
            elif action == "close_vote":
                if not self._has_admin_authority(meta):
                    raise ValueError("Only the Host can close the vote.")
                self.engine.close_vote()
            elif action == "claim_slayer":
                self.engine.claim_slayer(pid, str(msg.get("target_id", "")))
            elif action == "claim_gossip":
                self.engine.claim_gossip(
                    pid,
                    str(msg.get("statement_type", "")),
                    str(msg.get("target_id", "")),
                    msg.get("role_guess"),
                )
            elif action == "use_moonchild":
                self.engine.use_moonchild(pid, str(msg.get("target_id", "")))
            elif action == "use_savant":
                self.engine.use_savant(pid)
            elif action == "use_artist":
                self.engine.use_artist(
                    pid,
                    str(msg.get("question_type", "")),
                    msg.get("target_a"),
                    msg.get("target_b"),
                    msg.get("role_guess"),
                )
            elif action == "use_juggler":
                self.engine.use_juggler(pid, dict(msg.get("guesses") or {}))
            elif action == "use_klutz":
                self.engine.use_klutz(pid, str(msg.get("target_id", "")))
            elif action == "end_day_ready":
                force = bool(msg.get("force", False))
                if force:
                    self._require_admin(meta)
                self.engine.toggle_end_day_ready(pid, force=force)
            else:
                raise ValueError(f"Unknown action: {action}")
        else:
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
                    self._require_admin(meta)
                self.engine.ready_for_day(pid, force=force)
            elif action == "nominate":
                self.engine.nominate(pid, str(msg.get("target_id", "")))
            elif action == "trial_vote":
                self.engine.cast_trial_vote(pid, str(msg.get("verdict", "")))
            elif action == "close_trial":
                self._require_admin(meta)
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
            await ws.send(_dumps(payload))
        except Exception:
            pass

    async def broadcast(self) -> None:
        items = list(self.clients.items())
        if not items:
            return
        snapshot = self._build_broadcast_snapshot()
        frames = [(ws, _dumps(self.state_for_client(meta, snapshot=snapshot))) for ws, meta in items]
        results = await asyncio.gather(*(ws.send(frame) for ws, frame in frames), return_exceptions=True)
        for (ws, _), res in zip(frames, results):
            if isinstance(res, Exception):
                self.clients.pop(ws, None)

    async def handle_ws(self, ws: Any, _path: str | None = None) -> None:
        headers = _ws_headers(ws)
        remote = getattr(ws, "remote_address", None)
        self.clients[ws] = {
            "role": "player",
            "player_id": None,
            "is_local_host": is_direct_localhost(remote, headers),
            "is_proxied": _has_proxy_headers(headers),
            "host_authed": False,
            "tv_authed": False,
        }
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
    # HTTP GET Router
    # ------------------------------------------------------------------

    def handle_http_get(
        self,
        raw_path: str,
        *,
        remote_address: Any = None,
        headers: Any = None,
    ) -> tuple[http.HTTPStatus, list[tuple[str, str]], bytes] | None:
        path = raw_path.split("?", 1)[0]
        if path == "/ws":
            return None

        local_host = is_direct_localhost(remote_address, headers)
        accept_enc = str(headers.get("accept-encoding", "")) if headers else ""
        wants_gzip = "gzip" in accept_enc.lower()

        if path == "/" or path == "/index.html":
            return self._serve_static_file("index.html", wants_gzip=wants_gzip)

        # /host and /tv now work on BOTH localhost AND the domain (play.jarvisgamesuite.dk/host)!
        # Security is enforced via Host PIN / Room Code on the WebSocket connection.
        if path == "/host" or path == "/host.html":
            return self._serve_static_file("host.html", wants_gzip=wants_gzip)

        if path == "/tv" or path == "/tv.html":
            return self._serve_static_file("tv.html", wants_gzip=wants_gzip)

        if path == "/qr.png":
            body = self.qr_png()
            return (
                http.HTTPStatus.OK,
                [("Content-Type", "image/png"), ("Cache-Control", "no-cache")],
                body,
            )

        if path == "/api/info":
            body = _dumps(self.info_dict(include_code=local_host)).encode("utf-8")
            return (
                http.HTTPStatus.OK,
                [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-cache")],
                body,
            )

        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            if "/" in rel or "\\" in rel or ".." in rel or not rel:
                return (http.HTTPStatus.FORBIDDEN, [("Content-Type", "text/plain")], b"Forbidden")
            return self._serve_static_file(rel, wants_gzip=wants_gzip)

        return (http.HTTPStatus.NOT_FOUND, [("Content-Type", "text/plain")], b"Not Found")

    def _serve_static_file(
        self,
        filename: str,
        *,
        wants_gzip: bool = False,
    ) -> tuple[http.HTTPStatus, list[tuple[str, str]], bytes]:
        target = (STATIC_DIR / filename).resolve()
        if target.parent != STATIC_DIR.resolve() or not target.is_file():
            return (http.HTTPStatus.NOT_FOUND, [("Content-Type", "text/plain")], b"Not Found")

        mtime_ns = target.stat().st_mtime_ns
        cached = self._static_cache.get(filename)
        if cached is None or cached[0] != mtime_ns:
            suffix = target.suffix.lower()
            ctype = CONTENT_TYPES.get(suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            raw = target.read_bytes()
            gz = gzip.compress(raw, compresslevel=6) if suffix in COMPRESSIBLE_EXTENSIONS else None
            cached = (mtime_ns, ctype, raw, gz)
            self._static_cache[filename] = cached

        _, ctype, raw, gz = cached
        resp_headers = [
            ("Content-Type", ctype),
            ("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"),
            ("Pragma", "no-cache"),
            ("Vary", "Accept-Encoding"),
        ]
        if wants_gzip and gz is not None and len(gz) < len(raw):
            resp_headers.append(("Content-Encoding", "gzip"))
            return (http.HTTPStatus.OK, resp_headers, gz)
        return (http.HTTPStatus.OK, resp_headers, raw)


def _uses_modern_websockets_api() -> bool:
    sig = inspect.signature(websockets.serve)
    params = list(sig.parameters.keys())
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
            res = room.handle_http_get(
                request.path,
                remote_address=getattr(connection, "remote_address", None),
                headers=getattr(request, "headers", None),
            )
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
        from websockets.legacy.server import WebSocketServerProtocol

        class HostAwareProtocol(WebSocketServerProtocol):
            async def process_request(self, path: str, request_headers: Any):
                return room.handle_http_get(
                    path,
                    remote_address=self.remote_address,
                    headers=request_headers,
                )

        async def ws_handler_legacy(ws: Any, path: str = "/ws"):
            await room.handle_ws(ws, path)

        server = await websockets.serve(
            ws_handler_legacy,
            host,
            bind_port,
            create_protocol=HostAwareProtocol,
            ping_interval=20,
            ping_timeout=20,
        )

    if bind_port == 0 and server.sockets:
        room.port = server.sockets[0].getsockname()[1]

    return server
