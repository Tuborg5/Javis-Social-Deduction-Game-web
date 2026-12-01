#!/usr/bin/env python3
"""
Launch the Autonomous Game Master web app (Local LAN or Cloudflare Tunnel)!

Usage:
    python3 run_web.py                  # Local Wi-Fi / Hotspot LAN mode
    python3 run_web.py --tunnel         # Automatic Cloudflare HTTPS Tunnel (works on eduroam!)
    python3 run_web.py --public-url https://your-tunnel.trycloudflare.com
    python3 run_web.py --port 8080
    python3 run_web.py --fresh          # ignore previous saved game state
    python3 run_web.py --no-browser     # don't auto-open the Town Square TV view
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import webbrowser
from pathlib import Path

from web.lan import detect_lan_ip
from web.server import GameRoom, start_server
from web.tunnel import CloudflareTunnel

HERE = Path(__file__).resolve().parent
DEFAULT_STATE_FILE = HERE / "web_state.json"


def print_banner(room: GameRoom) -> None:
    if room.demo_mode:
        mode = f"DEMO TESTING MODE ({len(room.bot_ids())} Bots Pre-Seated)"
    elif room.public_url:
        mode = "Cloudflare Tunnel (HTTPS/WSS)"
    else:
        mode = "Local LAN"
    print()
    print("=" * 66)
    print(f"  AUTONOMOUS GAME MASTER  —  {mode}")
    print("=" * 66)
    if room.demo_mode:
        print(f"  Play solo right here  :  http://127.0.0.1:{room.port}/")
        print(f"  Town Square / TV view :  http://127.0.0.1:{room.port}/tv")
    else:
        print(f"  Players join on phone :  {room.join_url}")
        print(f"  Town Square / TV view :  http://127.0.0.1:{room.port}/tv")
        if room.public_url:
            print(f"  Public TV view        :  {room.tv_url}")
    print(f"  Room Code             :  {room.room_code}")
    print("-" * 66)
    if room.demo_mode:
        print("  Enter your name to take Seat #1 as Leader, then click Start!")
        print("  Bots will automatically play nights, votes, and trials with you.")
    else:
        print("  ZERO-SPOILER MODE: Secret roles are never printed here.")
        print("  Open the TV view on this screen so players can scan the QR!")
    print("  Press Ctrl+C to stop the server.")
    print("=" * 66)
    print(flush=True)


async def main_async(args: argparse.Namespace) -> None:
    is_demo = args.demo is not None
    state_file = None if is_demo else DEFAULT_STATE_FILE
    if state_file and args.fresh and state_file.exists():
        state_file.unlink()

    lan_ip = args.lan_ip or detect_lan_ip()
    room = GameRoom(
        lan_ip=lan_ip,
        port=args.port,
        public_url=args.public_url,
        state_file=state_file,
        demo_mode=is_demo,
        demo_bots=args.demo or 0,
    )
    server = await start_server(room, host=args.host, port=args.port)

    tunnel: CloudflareTunnel | None = None
    if args.tunnel:
        print("Starting Cloudflare Quick Tunnel (cloudflared)...", flush=True)
        tunnel = CloudflareTunnel(room.port)
        try:
            url = await tunnel.start()
            room.set_public_url(url)
            await room.broadcast()
        except Exception as exc:
            print(f"\n[ERROR] Could not start Cloudflare Tunnel:\n{exc}\n")
            server.close()
            await server.wait_closed()
            raise SystemExit(1)

    print_banner(room)

    if not args.no_browser:
        try:
            open_url = f"http://127.0.0.1:{room.port}/" if is_demo else f"http://127.0.0.1:{room.port}/tv"
            webbrowser.open(open_url)
        except Exception:
            pass

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if tunnel is not None:
            await tunnel.stop()
        server.close()
        await server.wait_closed()
        print("\nServer stopped cleanly.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Autonomous Game Master web server.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0 for LAN access)")
    parser.add_argument("--port", type=int, default=8000, help="Port number (default: 8000)")
    parser.add_argument("--lan-ip", default=None, help="Override detected LAN IP shown in QR code")
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Automatically open a Cloudflare Quick Tunnel (https://*.trycloudflare.com) — bypasses eduroam isolation!",
    )
    parser.add_argument(
        "--public-url",
        default=None,
        help="Manually set a public tunnel URL (e.g. https://example.trycloudflare.com) for the QR code",
    )
    parser.add_argument(
        "--demo",
        nargs="?",
        const=6,
        type=int,
        default=None,
        help="Start in solo testing mode with N pre-populated bot players (default: 6 bots -> 7p table with you)",
    )
    parser.add_argument("--fresh", action="store_true", help="Start a fresh lobby (clears saved web_state.json)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the TV Town Square page")
    args = parser.parse_args()

    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
