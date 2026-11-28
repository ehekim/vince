"""Vince CLI giriş noktası (`python -m vince`)."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from vince import __version__
from vince.config import ROOT_DIR, cfg, get_logger

logger = get_logger(__name__)


def run_check() -> int:
    from vince.audio.wakeword import get_wakeword_phrases

    print(f"🤖 Vince v{__version__} — Sistem Kontrolü")
    print(f"   Kök dizin     : {ROOT_DIR}")
    print(f"   Model         : {cfg('gemini', 'model', default='gemini-3.1-flash-live-preview')}")
    print(f"   Ses           : {cfg('gemini', 'voice', default='Puck')}")
    print(f"   Uyku modu     : {cfg('gemini', 'sleep_mode', 'enabled', default=True)}")
    print(f"   Uyandırma     : {get_wakeword_phrases()}")
    print(f"   Kamera        : {cfg('camera', 'enabled', default=False)} ({cfg('camera', 'indices', default=[0])})")
    print(f"   Robot modu    : {cfg('robot', 'mode', default='mock')}")

    def _ok(name: str, present: bool, required: bool = False) -> bool:
        mark = "✅" if present else ("❌ EKSİK" if required else "⚪ opsiyonel")
        print(f"   {name:<16}: {mark}")
        return present or not required

    ok = True
    ok &= _ok("GEMINI_API_KEY", bool(os.environ.get("GEMINI_API_KEY", "").strip()), required=True)
    _ok("EVREN_API_KEY", bool(os.environ.get("EVREN_API_KEY", "").strip()))
    _ok("SPOTIFY_CLIENT_ID", bool(os.environ.get("SPOTIFY_CLIENT_ID", "").strip()))

    from vince.tools.registry import TOOLS_DEFINITIONS
    print(f"   Araç sayısı   : {len(TOOLS_DEFINITIONS)} araç hazır")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="vince", description="Vince — Sesten Sese Masaüstü Robot & PC Asistanı")
    parser.add_argument("--cli", action="store_true", help="Arayüz yerine terminal modunda başlatır")
    parser.add_argument("--check", action="store_true", help="Yapılandırma ve API anahtarlarını kontrol eder")
    parser.add_argument("--models", action="store_true", help="Hesabındaki Gemini Live modellerini listeler")
    parser.add_argument("--spotify-login", action="store_true", help="Spotify Web API tek seferlik girişi başlatır")
    parser.add_argument("--no-sleep", action="store_true", help="Uyku modunu kapatıp doğrudan canlı başlar")
    args = parser.parse_args(argv)

    if args.check:
        sys.exit(run_check())
    if args.models:
        from vince.live_engine import list_live_models
        for m in list_live_models():
            print(m)
        return
    if args.spotify_login:
        from vince.tools.spotify import login_interactive
        login_interactive()
        return

    if not args.cli and not args.no_sleep:
        from vince.ui.app import launch_app
        launch_app()
        return

    from vince.live_engine import run_live
    try:
        asyncio.run(run_live(force_no_sleep=args.no_sleep))
    except KeyboardInterrupt:
        logger.info("Program sonlandırıldı.")


if __name__ == "__main__":
    main()
