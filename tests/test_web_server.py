"""End-to-end HTTP + WebSocket integration tests for the local LAN server."""

import asyncio
import json
import random
import urllib.error
import urllib.request

import pytest
import websockets

from web.server import GameRoom, start_server


async def _http_get(url: str) -> tuple[int, dict[str, str], bytes]:
    def _fetch():
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers.items()), e.read()

    return await asyncio.to_thread(_fetch)


async def _recv_until_state(ws, predicate=None, timeout: float = 3.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_event_loop().time()
        assert remaining > 0, "Timed out waiting for WebSocket state"
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        msg = json.loads(raw)
        if msg.get("type") == "state" and (predicate is None or predicate(msg)):
            return msg


def test_http_routes_qr_and_security(tmp_path):
    async def run():
        room = GameRoom(lan_ip="127.0.0.1", port=0, state_file=tmp_path / "state.json")
        server = await start_server(room, host="127.0.0.1", port=0)
        base = f"http://127.0.0.1:{room.port}"
        try:
            status, headers, body = await _http_get(f"{base}/")
            assert status == 200
            assert b"Autonomous Game Master" in body

            status, _, body = await _http_get(f"{base}/tv")
            assert status == 200
            assert b"Town Square" in body

            status, headers, body = await _http_get(f"{base}/qr.png")
            assert status == 200
            assert body.startswith(b"\x89PNG\r\n\x1a\n")

            status, _, body = await _http_get(f"{base}/api/info")
            assert status == 200
            info = json.loads(body.decode("utf-8"))
            assert info["room_code"] == room.room_code
            assert info["phase"] == "lobby"
            assert info["is_tunneled"] is False

            # Switching to a Cloudflare tunnel public_url updates info & QR code
            qr_before = room.qr_png()
            room.set_public_url("https://demo-clocktower.trycloudflare.com/")
            status, _, body = await _http_get(f"{base}/api/info")
            info2 = json.loads(body.decode("utf-8"))
            assert info2["is_tunneled"] is True
            assert info2["url"] == "https://demo-clocktower.trycloudflare.com/"
            assert info2["tv_url"] == "https://demo-clocktower.trycloudflare.com/tv"
            status, _, qr_after = await _http_get(f"{base}/qr.png")
            assert status == 200 and qr_after.startswith(b"\x89PNG")
            assert qr_after != qr_before

            status, _, body = await _http_get(f"{base}/static/app.js")
            assert status == 200
            assert b"WebSocket" in body

            # Path traversal must be blocked!
            status, _, _ = await _http_get(f"{base}/static/../server.py")
            assert status in (403, 404)
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_websocket_full_botc_round_zero_spoilers_and_reconnect(tmp_path):
    async def run():
        state_path = tmp_path / "web_state.json"
        room = GameRoom(lan_ip="127.0.0.1", port=0, state_file=state_path, rng=random.Random(42))
        server = await start_server(room, host="127.0.0.1", port=0)
        ws_url = f"ws://127.0.0.1:{room.port}/ws"

        clients = []
        tokens = {}
        try:
            # Connect TV client
            tv_ws = await websockets.connect(ws_url)
            clients.append(tv_ws)
            await tv_ws.send(json.dumps({"type": "hello", "role": "tv"}))
            tv_state = await _recv_until_state(tv_ws)
            assert tv_state["private"] is None

            # Connect 5 players
            player_wss = []
            for i in range(1, 6):
                pws = await websockets.connect(ws_url)
                clients.append(pws)
                player_wss.append(pws)
                await pws.send(json.dumps({"type": "hello", "role": "player"}))
                await _recv_until_state(pws)
                await pws.send(json.dumps({"type": "join", "name": f"Alice{i}"}))
                # Read joined message
                while True:
                    msg = json.loads(await asyncio.wait_for(pws.recv(), timeout=2))
                    if msg["type"] == "joined":
                        tokens[msg["player_id"]] = msg["token"]
                        break

            # Leader (player 1) shuffles & starts BotC game
            await player_wss[0].send(json.dumps({"type": "set_config", "game_type": "botc", "small_game_evil_info": True}))
            await player_wss[0].send(json.dumps({"type": "start_game"}))

            # Verify TV gets Night 1 state with ZERO secret roles
            tv_started = await _recv_until_state(tv_ws, lambda m: m["game"] is not None)
            assert tv_started["private"] is None
            assert tv_started["game"]["phase"] == "night_actions"
            for p in tv_started["game"]["players"]:
                assert "role" not in p

            # Verify every player gets their own private role & prompt
            pstates = []
            for pws in player_wss:
                st = await _recv_until_state(pws, lambda m: m["game"] is not None and m["private"] is not None)
                pstates.append(st)
                assert st["private"]["me"]["shown_role"]
                assert st["private"]["action"] is not None

            # Test reconnect for player 1 via saved token!
            p1_id = pstates[0]["my_id"]
            p1_role = pstates[0]["private"]["me"]["shown_role"]
            await player_wss[0].close()
            p1_new = await websockets.connect(ws_url)
            clients.append(p1_new)
            player_wss[0] = p1_new
            await p1_new.send(json.dumps({"type": "hello", "role": "player", "token": tokens[p1_id]}))
            reconnected = await _recv_until_state(p1_new, lambda m: m["my_id"] == p1_id)
            assert reconnected["private"]["me"]["shown_role"] == p1_role

            # Submit Night 1 actions for all 5 players
            for pws, st in zip(player_wss, pstates):
                act = st["private"]["action"]
                if act["type"] == "decoy":
                    await pws.send(json.dumps({"type": "night_action", "targets": []}))
                else:
                    await pws.send(json.dumps({"type": "night_action", "targets": act["allowed"][: act["picks"]]}))

            # TV transitions to night_results
            tv_res = await _recv_until_state(tv_ws, lambda m: m["game"]["phase"] == "night_results")
            assert tv_res["game"]["night"] == 1

            # Leader forces dawn -> Day 1 discussion
            await player_wss[0].send(json.dumps({"type": "ready_dawn", "force": True}))
            tv_day = await _recv_until_state(tv_ws, lambda m: m["game"]["phase"] == "day_discussion")
            assert tv_day["game"]["day"] == 1

            # Verify persistence file was written and reloads cleanly!
            assert state_path.exists()
            reloaded = GameRoom(lan_ip="127.0.0.1", port=0, state_file=state_path)
            assert reloaded.engine is not None
            assert reloaded.engine.phase == "day_discussion"
            assert reloaded.engine.day == 1
        finally:
            for c in clients:
                try:
                    await c.close()
                except Exception:
                    pass
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_websocket_javis_lobby_and_mafia_chat(tmp_path):
    async def run():
        room = GameRoom(lan_ip="127.0.0.1", port=0, state_file=tmp_path / "j.json", rng=random.Random(7))
        server = await start_server(room, host="127.0.0.1", port=0)
        ws_url = f"ws://127.0.0.1:{room.port}/ws"

        wss = []
        try:
            for i in range(1, 7):
                ws = await websockets.connect(ws_url)
                wss.append(ws)
                await ws.send(json.dumps({"type": "hello", "role": "player"}))
                await _recv_until_state(ws)
                await ws.send(json.dumps({"type": "join", "name": f"Bob{i}"}))
                while True:
                    m = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                    if m["type"] == "joined":
                        break

            await wss[0].send(json.dumps({"type": "set_config", "game_type": "javis"}))
            await wss[0].send(json.dumps({"type": "start_game"}))

            states = [
                await _recv_until_state(ws, lambda m: m["game"] is not None and m["game"]["game_type"] == "javis")
                for ws in wss
            ]
            # Find Mafia players and verify only Mafia get mafia_chat
            mafia_idx = [i for i, s in enumerate(states) if s["private"]["me"]["is_mafia"]]
            town_idx = [i for i, s in enumerate(states) if not s["private"]["me"]["is_mafia"]]
            assert len(mafia_idx) >= 2
            assert states[town_idx[0]]["private"]["mafia_chat"] is None

            await wss[mafia_idx[0]].send(json.dumps({"type": "mafia_chat", "text": "Target #1 tonight"}))
            st_m2 = await _recv_until_state(
                wss[mafia_idx[1]],
                lambda m: m["private"]["mafia_chat"] and len(m["private"]["mafia_chat"]) == 1,
            )
            assert st_m2["private"]["mafia_chat"][0]["text"] == "Target #1 tonight"
        finally:
            for ws in wss:
                try:
                    await ws.close()
                except Exception:
                    pass
            server.close()
            await server.wait_closed()

    asyncio.run(run())


@pytest.mark.parametrize("game_type", ["botc", "javis"])
def test_demo_mode_solo_human_vs_populated_bots(game_type):
    """A single human joins a pre-populated 6-bot table and plays a complete round smoothly."""
    async def run():
        room = GameRoom(
            lan_ip="127.0.0.1",
            port=0,
            demo_mode=True,
            demo_bots=6,
            rng=random.Random(123),
        )
        server = await start_server(room, host="127.0.0.1", port=0)
        ws_url = f"ws://127.0.0.1:{room.port}/ws"

        try:
            async with websockets.connect(ws_url) as ws:
                await ws.send(json.dumps({"type": "hello", "role": "player"}))
                st0 = await _recv_until_state(ws)
                assert st0["room"]["demo_mode"] is True
                assert len(st0["room"]["lobby_players"]) == 6

                # Solo human joins -> placed at Seat 1 and promoted to Leader!
                await ws.send(json.dumps({"type": "join", "name": "Tobias"}))
                st = await _recv_until_state(ws, lambda m: m["my_id"] is not None)
                assert st["is_leader"] is True
                assert st["room"]["lobby_players"][0]["name"] == "Tobias"
                assert len(st["room"]["lobby_players"]) == 7

                # Add & remove a bot via lobby buttons
                await ws.send(json.dumps({"type": "add_bot"}))
                st = await _recv_until_state(ws, lambda m: len(m["room"]["lobby_players"]) == 8)
                await ws.send(json.dumps({"type": "remove_bot"}))
                st = await _recv_until_state(ws, lambda m: len(m["room"]["lobby_players"]) == 7)

                # Switch game mode and Start!
                await ws.send(json.dumps({"type": "set_config", "game_type": game_type}))
                await ws.send(json.dumps({"type": "start_game"}))
                st = await _recv_until_state(ws, lambda m: m["game"] is not None)
                assert st["game"]["phase"] == "night_actions"
                # All 6 bots already submitted automatically -> progress should show 6 / 7!
                assert st["game"]["progress"]["done"] == 6

                # Human submits Night 1 action -> immediately resolves to night_results!
                act = st["private"]["action"]
                if act["type"] == "decoy":
                    await ws.send(json.dumps({"type": "night_action", "targets": [], "skip": True}))
                elif act["type"] == "toggle_self":
                    await ws.send(json.dumps({"type": "night_action", "mode": "skip", "skip": True}))
                elif act["type"] == "ars_action":
                    await ws.send(json.dumps({"type": "night_action", "mode": "douse", "targets": [act["allowed"][0]]}))
                else:
                    picks = act["picks"]
                    allowed = act["allowed"]
                    if act.get("first_excludes_self"):
                        first = next(p for p in allowed if p != st["my_id"])
                        chosen = [first, allowed[0]]
                    else:
                        chosen = allowed[:picks]
                    await ws.send(json.dumps({"type": "night_action", "targets": chosen}))

                st = await _recv_until_state(ws, lambda m: m["game"]["phase"] == "night_results")
                # Human clicks Ready for Day -> bots already ready -> immediately enters Day 1!
                await ws.send(json.dumps({"type": "ready_dawn"}))
                target_day_phase = "day_discussion" if game_type == "botc" else "day_nominations"
                st = await _recv_until_state(ws, lambda m: m["game"]["phase"] == target_day_phase)
                assert st["game"]["day"] == 1

                # Test Demo Bot Nominate button!
                await ws.send(json.dumps({"type": "demo_bot_nominate"}))
                st = await _recv_until_state(
                    ws,
                    lambda m: m["game"]["phase"] in ("day_vote", "day_trial", "night_actions", "game_over"),
                )
                assert st["game"]["phase"] in ("day_vote", "day_trial", "night_actions", "game_over")
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())
