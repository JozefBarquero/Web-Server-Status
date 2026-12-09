"""Optional CustomTkinter front-end.

Imported only when a display is available.  Headless deployments never import
this module, so customtkinter is not needed in containers or systemd units.
"""
from __future__ import annotations

import threading
import webbrowser
from typing import TYPE_CHECKING

from alerts import AlertEngine, TelegramBot
from authdb import AuthDB
from collectors import get_ip
from logger import get_logger
from runtime_settings import RuntimeSettings
from storage import Storage
from web.server import create_server

if TYPE_CHECKING:  # pragma: no cover
    from config import Config

log_system = get_logger("system")


def run(cfg: "Config", authdb: "AuthDB | None" = None,
        settings: "RuntimeSettings | None" = None) -> int:
    import customtkinter as ctk

    storage = Storage(cfg)
    storage.start_retention_thread()
    authdb = authdb or AuthDB(cfg)
    if settings is None:
        settings = RuntimeSettings(cfg, authdb)
        settings.load()
    engine = AlertEngine(cfg, storage)
    bot = TelegramBot(cfg)
    settings.attach(engine, bot)
    server = create_server(cfg, storage, engine,
                           authdb=authdb, settings=settings)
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

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("green")
    root = ctk.CTk()
    root.title("Server Monitor")
    root.geometry("440x320")
    root.resizable(False, False)

    header = ctk.CTkLabel(root, text="SERVER MONITOR",
                          font=ctk.CTkFont(size=20, weight="bold"))
    header.pack(pady=(22, 4))
    subtitle = ctk.CTkLabel(root, text="Panel de estado activo",
                            text_color=("#2e7d32", "#7ee787"))
    subtitle.pack(pady=(0, 16))

    card = ctk.CTkFrame(root, corner_radius=12)
    card.pack(fill="x", padx=28)

    for label, value in (
        ("IP local", ip),
        ("Puerto", str(cfg.port)),
        ("Acceso", "https" if cfg.tls_enabled else "http"),
        ("Usuarios", str(len(authdb.list_users()))),
    ):
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=5)
        ctk.CTkLabel(row, text=label, anchor="w",
                     text_color=("#4b5563", "#a0a5ae")).pack(side="left")
        ctk.CTkLabel(row, text=value, anchor="e",
                     font=ctk.CTkFont(family="monospace")).pack(side="right")

    actions = ctk.CTkFrame(root, fg_color="transparent")
    actions.pack(fill="x", padx=28, pady=18)

    def open_dashboard() -> None:
        scheme = "https" if cfg.tls_enabled else "http"
        webbrowser.open(f"{scheme}://{ip}:{cfg.port}/login")

    ctk.CTkButton(actions, text="Abrir dashboard",
                  command=open_dashboard).pack(side="left", expand=True,
                                               fill="x", padx=(0, 6))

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
        authdb.close()
        root.destroy()

    ctk.CTkButton(actions, text="Detener", command=shutdown,
                  fg_color="#7f1d1d", hover_color="#991b1b").pack(
        side="left", expand=True, fill="x", padx=(6, 0))

    root.protocol("WM_DELETE_WINDOW", shutdown)

    try:
        root.mainloop()
    except KeyboardInterrupt:
        shutdown()
    return 0


__all__ = ["run"]
