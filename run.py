#!/usr/bin/env python3
"""WebLauncher · 新版入口（Python，取代旧 bat 逻辑）"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn
from weblauncher.config import load_config
from weblauncher.main import create_app, start_plugin_watcher


def main():
    if sys.version_info < (3, 8):
        print("[ERROR] WebLauncher requires Python 3.8 or newer.")
        print("        You are running:", sys.version)
        print("        Install a newer Python from https://www.python.org/downloads/")
        print('        (tick "Add python.exe to PATH"), then delete the .venv folder')
        print("        and run the start script again.")
        input("Press Enter to exit...")
        sys.exit(1)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(Path(__file__).parent / "logs" / "server.log",
                                encoding="utf-8"),
        ],
    )

    cfg = load_config()
    start_plugin_watcher()
    app = create_app()

    from weblauncher.api import lan_ips
    port = int(cfg.get("port", 8765))
    print()
    print("=" * 56)
    print("  🌸 WebLauncher 已启动")
    print(f"  本机访问     http://127.0.0.1:{port}")
    for ip in lan_ips():
        print(f"  局域网访问   http://{ip}:{port}")
    print("  插件目录     apps/（放入插件自动热加载，约 10 秒内生效）")
    print("=" * 56)
    print()

    uvicorn.run(app, host=cfg.get("host", "0.0.0.0"), port=port, log_level="warning")


if __name__ == "__main__":
    main()
