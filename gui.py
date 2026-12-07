"""Optional Tkinter front-end.  Imported only when a display is available."""
from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from alerts import AlertEngine, TelegramBot
from collectors import get_ip
from logger import get_logger
from storage import Storage
from web.server import create_server

if TYPE_CHECKING:  # pragma: no cover
    from config import Config

log_system = get_logger("system")


def run(cfg: "Config") -> int:
    import tkinter as tk

    storage = Storage(cfg)
    storage.start_retention_thread()
    engine = AlertEngine(cfg, storage)
    bot = TelegramBot(cfg)
    server = create_server(cfg, storage, engine)
    server_thread = threading.Thread(target=server.serve_forever,
                                     name="http-server", daemon=True)
    server_thread.start()
    monitor_thread = threading.Thread(target=engine.monitor_loop,
                                      kwargs={"interval": 30},
                                      name="temperature-monitor", daemon=True)
    monitor_thread.start()
    bot_thread = bot.start()

    ip = get_ip()
    engine.send_lifecycle("started", ip, cfg.port)

    root = tk.Tk()
    root.title("Linux Monitor")
    root.geometry("380x190")
    root.resizable(False, False)

    tk.Label(root, text="SERVER STATUS", font=("Arial", 10, "bold")).pack(pady=6)
    tk.Label(root, text=f"Local IP: {ip}").pack()
    tk.Label(root, text=f"Port: {cfg.port}").pack()
    tk.Label(root, text=f"Auth: {cfg.auth_mode}").pack()
    tk.Label(root, text="Web Service Active", fg="green").pack(pady=10)

    shutdown_done = {"value": False}

    def shutdown() -> None:
        if shutdown_done["value"]:
            return
        shutdown_done["value"] = True
        log_system.info("GUI closed; shutting down")
        engine.send_recovery("monitor detenido")
        bot.stop()
        if bot_thread is not None:
            bot_thread.join(timeout=1.0)
        engine.stop()
        server.shutdown()
        server.server_close()
        storage.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", shutdown)

    try:
        root.mainloop()
    except KeyboardInterrupt:
        shutdown()
    return 0


__all__ = ["run"]
