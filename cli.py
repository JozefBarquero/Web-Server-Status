"""Command line interface for server-monitor.

Only standard library: argparse.  The parser deliberately holds ``None`` as
default for every value so that :mod:`config` can apply the documented
precedence: CLI > environment > TOML > defaults.
"""
from __future__ import annotations

import argparse

VERSION = "2.0.0"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="monitor.py",
        description="Lightweight Linux server monitor (dashboard + alerts).",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="TOML config file (default: ~/.config/server-monitor/config.toml)",
    )
    parser.add_argument("--bind", metavar="IP", default=None,
                        help="listen address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None,
                        help="listen port (default: 54001)")
    parser.add_argument("--no-gui", action="store_true", default=None,
                        help="do not open the Tkinter window")
    parser.add_argument("--no-auth", action="store_true", default=None,
                        help="disable HTTP auth (requires --i-know-what-im-doing)")
    parser.add_argument("--i-know-what-im-doing", action="store_true",
                        default=None, dest="i_know_what_im_doing",
                        help="confirm insecure opt-in choices")
    parser.add_argument("--auth-mode", choices=("bearer", "basic", "none"),
                        default=None, help="HTTP authentication scheme")
    parser.add_argument("--threshold-warn", type=float, default=None,
                        help="warning temperature in Celsius (default: 75)")
    parser.add_argument("--threshold-crit", type=float, default=None,
                        help="critical temperature in Celsius (default: 85)")
    parser.add_argument("--threshold-emergency", type=float, default=None,
                        help="emergency temperature in Celsius (default: 90)")
    parser.add_argument("--cooldown", type=int, default=None,
                        help="seconds between repeated alerts (default: 300)")
    parser.add_argument("--recovery-margin", type=float, default=None,
                        help="hysteresis margin in Celsius (default: 5)")
    parser.add_argument("--quiet-hours", default=None, metavar="HH:MM-HH:MM",
                        help="mute non-critical alerts in this window")
    parser.add_argument("--log-dir", metavar="PATH", default=None,
                        help="directory for log files")
    parser.add_argument("--log-level",
                        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
                        default=None, help="console/file log level")
    parser.add_argument("--tls-cert", metavar="PATH", default=None,
                        help="TLS certificate (PEM)")
    parser.add_argument("--tls-key", metavar="PATH", default=None,
                        help="TLS private key (PEM)")
    parser.add_argument("--storage", action=argparse.BooleanOptionalAction,
                        default=None, help="enable/disable SQLite history")
    parser.add_argument("--sqlite-path", metavar="PATH", default=None,
                        help="SQLite database path")
    parser.add_argument("--retention-days", type=int, default=None,
                        help="days of history to keep (default: 30)")
    parser.add_argument("--rate-limit", type=int, default=None, dest="rate_limit",
                        help="requests per minute per IP (default: 60)")
    parser.add_argument("--dev", action="store_true", default=None,
                        help="development mode (reserved: reload static files)")
    parser.add_argument("--version", action="version",
                        version=f"server-monitor {VERSION}")
    return parser


def parse_args(argv: list[str]) -> argparse.Namespace:
    return build_parser().parse_args(argv)
