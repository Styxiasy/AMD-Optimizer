#!/usr/bin/env python3
"""PulseTune launcher entry point.

Run on Windows:
    py -m pip install -r requirements.txt
    py app.py

Before tuning, run the read-only hardware check:
    py app.py --smoke-test
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

if getattr(sys, "frozen", False):
    # PyInstaller build: bundled files (web/, modules) live under sys._MEIPASS.
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    APP_CMD = "PulseTune.exe"
else:
    ROOT = Path(__file__).resolve().parent
    APP_CMD = "python app.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import VERSION  # noqa: E402  # single source of truth
from engine.manager import Manager  # noqa: E402
from engine.server import make_server  # noqa: E402


def build_parser():
    parser = argparse.ArgumentParser(
        description="PulseTune: AMD Radeon game launcher, benchmark, and safe auto-tuner."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=3000, help="Port (default: 3000).")
    parser.add_argument(
        "--mode",
        choices=("auto", "live", "sim"),
        default=os.environ.get("PULSETUNE_MODE", "auto").lower(),
        help="auto: use ADLX if possible, else simulation. live: try ADLX first. sim: force simulation.",
    )
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("PULSETUNE_DATA_DIR"),
        help="Folder for state.json (default: ./data next to app.py).",
    )
    parser.add_argument(
        "--sim-gpu",
        default=os.environ.get("PULSETUNE_SIM_GPU"),
        help=(
            "Name of the AMD Radeon GPU the simulation backend should model, e.g. "
            "'AMD Radeon RX 7900 XTX' (default: the RX 6650 XT reference card). "
            "Only used when the ADLX runtime is unavailable."
        ),
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser window.")
    parser.add_argument(
        "--web",
        action="store_true",
        help="Run the web dashboard in a browser instead of the native desktop window.",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Run the read-only ADLX hardware check, print diagnostics, and exit. No settings are changed.",
    )
    parser.add_argument("--version", action="version", version=f"PulseTune {VERSION}")
    return parser


def _smoke_mark(status):
    return {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}.get(status, "INFO")


def run_smoke_cli():
    """Print the read-only hardware smoke-test report. Never starts Manager."""
    from engine.providers import run_hardware_smoke_test

    print("")
    print(f"  PulseTune {VERSION}  |  Read-only hardware smoke test")
    print("  This test reads ADLX data only. It does not reset, tune, or change any GPU setting.")
    print("")
    report = run_hardware_smoke_test(sample_count=3, interval=0.35)
    if report.get("gpu"):
        print(f"  GPU: {report['gpu']}")
    if report.get("adlx_version") or report.get("package_version"):
        print(
            f"  AMD ADLX: {report.get('adlx_version') or 'not reported'}  |  "
            f"amd-adlx package: {report.get('package_version') or 'not reported'}"
        )
    print("")
    for check in report.get("checks") or []:
        print(f"  [{_smoke_mark(check.get('status'))}] {check.get('label')}: {check.get('detail')}")
        if check.get("hint"):
            print(f"         Hint: {check['hint']}")
    print("")
    print(f"  Result: {str(report.get('status', 'fail')).upper()}")
    print(f"  {report.get('summary', '')}")
    print("")
    return 0 if report.get("status") in ("pass", "warn") else 1


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.smoke_test:
        return run_smoke_cli()
    data_dir = args.data_dir
    if data_dir is None and getattr(sys, "frozen", False):
        # Single-file exe: keep state.json outside the temporary unpack folder.
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        data_dir = str(Path(base) / "PulseTune" / "data")
    manager = Manager(mode=args.mode, data_dir=data_dir, sim_gpu_name=args.sim_gpu)

    # The native desktop window is the primary interface. It talks to the
    # Manager directly with no HTTP/browser in the loop. The web dashboard is
    # kept as an opt-in fallback for headless or remote use (--web).
    if not args.web:
        try:
            from native.app import run_native

            print("")
            print(f"  PulseTune {VERSION}  |  AMD Radeon Game Launcher and Safe Auto-Tuner")
            mode_text = "LIVE AMD ADLX" if manager.mode == "live" else "SIMULATION (no AMD ADLX runtime)"
            print(f"  Backend: {mode_text}")
            if manager.fallback_reason:
                print(f"  ADLX fallback: {manager.fallback_reason}")
            if manager.tuning_blocked_reason:
                print(f"  Tuning blocked: {manager.tuning_blocked_reason}")
                print(f"  GPU: {manager.info['name']}")
                print(f"  Before tuning, run:  {APP_CMD} --smoke-test  (read-only hardware check)")
                print("  Opening the native desktop window…")
                print("")
                try:
                    return run_native(manager)
                except Exception as exc:
                    print(f"\nNative UI could not start ({exc}). Falling back to the web dashboard.", file=sys.stderr)
                    manager.stop()
                    manager = Manager(mode=args.mode, data_dir=data_dir, sim_gpu_name=args.sim_gpu)
        except Exception as exc:
            print(f"\nNative UI could not start ({exc}). Falling back to the web dashboard.", file=sys.stderr)

    try:
        server = make_server(args.host, args.port, manager, ROOT / "web")
    except OSError as exc:
        manager.stop()
        print(f"\nPulseTune could not open port {args.port}: {exc}", file=sys.stderr)
        print(f"Close the other program using the port, or run:  {APP_CMD} --port 3010", file=sys.stderr)
        return 1

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{args.port}/"
    print("")
    print(f"  PulseTune {VERSION}  |  AMD Radeon Game Launcher and Safe Auto-Tuner")
    mode_text = "LIVE AMD ADLX" if manager.mode == "live" else "SIMULATION (no AMD ADLX runtime)"
    print(f"  Backend: {mode_text}")
    if manager.fallback_reason:
        print(f"  ADLX fallback: {manager.fallback_reason}")
    if manager.tuning_blocked_reason:
        print(f"  Tuning blocked: {manager.tuning_blocked_reason}")
    print(f"  GPU: {manager.info['name']}")
    print(f"  Open: {url}")
    print(f"  Before tuning, run:  {APP_CMD} --smoke-test  (read-only hardware check)")
    print("  Press Ctrl+C to stop. Tuning stays active until reset or reboot.")
    print("")

    if not args.no_browser:
        def _open():
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Timer(0.7, _open).start()

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nStopping PulseTune...")
    finally:
        try:
            server.server_close()
        finally:
            manager.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
