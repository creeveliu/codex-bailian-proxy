"""CLI for codex-bailian-proxy: start, stop, status, setup, uninstall."""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

PIDFILE = Path.home() / ".codex-bailian-proxy.pid"
LOGFILE = Path.home() / ".codex-bailian-proxy.log"
BACKUP_FILE = Path.home() / ".codex-bailian-proxy.config.bak"
DEFAULT_PORT = 4000
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"
CODEX_CONFIG_DIR = Path.home() / ".codex"
INSTALL_DIR = Path.home() / ".codex-bailian-proxy"

PROVIDER_NAME = "bailian_coding_proxy"

CODEX_PROVIDER_BLOCK = """
[model_providers.{provider}]
name = "Bailian Coding Plan Proxy"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
"""


def _read_pid():
    if PIDFILE.exists():
        try:
            return int(PIDFILE.read_text().strip())
        except ValueError:
            pass
    return None


def _is_running(pid):
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _find_original_backup():
    baks = sorted(CODEX_CONFIG_DIR.glob("config.toml.bak-bailian-proxy-*"))
    return baks[0] if baks else None


def _save_backup():
    if BACKUP_FILE.exists():
        return
    if not CODEX_CONFIG.exists():
        return

    text = CODEX_CONFIG.read_text()

    if f'model_provider = "{PROVIDER_NAME}"' in text:
        original = _find_original_backup()
        if original:
            BACKUP_FILE.write_text(original.read_text())
            return
        lines = text.splitlines(keepends=True)
        cleaned = []
        skip_block = False
        for line in lines:
            if line.strip().startswith(f"model_providers.{PROVIDER_NAME}"):
                skip_block = True
                continue
            if skip_block:
                if line.strip().startswith("["):
                    skip_block = False
                else:
                    continue
            if re.match(r'^model_provider\s*=', line):
                continue
            if re.match(r'^model\s*=', line):
                continue
            cleaned.append(line)
        BACKUP_FILE.write_text("".join(cleaned))
        return

    BACKUP_FILE.write_text(text)


def _apply_config(port, model):
    if not CODEX_CONFIG.exists():
        return False
    _save_backup()
    text = CODEX_CONFIG.read_text()
    if f"model_providers.{PROVIDER_NAME}" not in text:
        text += CODEX_PROVIDER_BLOCK.format(provider=PROVIDER_NAME, port=port)
    text = re.sub(r'^model_provider\s*=.*$', f'model_provider = "{PROVIDER_NAME}"', text, flags=re.MULTILINE)
    text = re.sub(r'^model\s*=.*$', f'model = "{model}"', text, flags=re.MULTILINE)
    CODEX_CONFIG.write_text(text)
    return True


def _revert_config():
    if not BACKUP_FILE.exists():
        return
    if not CODEX_CONFIG.exists():
        BACKUP_FILE.unlink(missing_ok=True)
        return
    CODEX_CONFIG.write_text(BACKUP_FILE.read_text())
    BACKUP_FILE.unlink()
    print("✓ Codex config restored from backup")


def cmd_start(args):
    pid = _read_pid()
    if _is_running(pid):
        print(f"Proxy already running (PID {pid}) on port {args.port}")
        return

    from .proxy import BailianProxyConfig
    config = BailianProxyConfig(upstream_url=args.upstream, api_key=args.api_key, model=args.model)
    config.validate()

    port = args.port
    host = args.host

    child = subprocess.Popen(
        [sys.executable, "-m", "codex_bailian_proxy.proxy", "--port", str(port), "--host", host],
        stdout=open(LOGFILE, "a"), stderr=subprocess.STDOUT, start_new_session=True,
    )
    PIDFILE.write_text(str(child.pid))
    print(f"Proxy started (PID {child.pid}) on http://{host}:{port}/v1")
    print(f"Logs: {LOGFILE}")

    if _apply_config(port, config.model):
        print(f"✓ Codex config updated → provider={PROVIDER_NAME}, model={config.model}")
        print("  Restart Codex for changes to take effect.")


def cmd_stop(args):
    pid = _read_pid()
    if not _is_running(pid):
        print("Proxy is not running.")
        PIDFILE.unlink(missing_ok=True)
    else:
        os.kill(pid, signal.SIGTERM)
        PIDFILE.unlink(missing_ok=True)
        print(f"Proxy stopped (was PID {pid}).")
    _revert_config()


def cmd_status(args):
    pid = _read_pid()
    if _is_running(pid):
        print(f"Proxy is running (PID {pid})")
    else:
        print("Proxy is not running.")
        PIDFILE.unlink(missing_ok=True)

    if CODEX_CONFIG.exists():
        if tomllib is None:
            print(f"\nCodex config found at {CODEX_CONFIG} (install tomli to parse it)")
            return
        with open(CODEX_CONFIG, "rb") as f:
            cfg = tomllib.load(f)
        provider = cfg.get("model_provider", "")
        model = cfg.get("model", "")
        print(f"\nCodex config ({CODEX_CONFIG}):")
        print(f"  model_provider = {provider!r}")
        print(f"  model          = {model!r}")
        if provider == PROVIDER_NAME:
            print("  ✓ Codex is configured to use bailian proxy")
        else:
            print("  ✗ Codex is NOT using bailian proxy")
    else:
        print(f"\nNo Codex config found at {CODEX_CONFIG}")


def cmd_setup(args):
    port = args.port or DEFAULT_PORT
    if not CODEX_CONFIG.exists():
        print(f"Error: {CODEX_CONFIG} not found. Install Codex first.")
        return
    if _apply_config(port, args.model):
        print(f"✓ Updated {CODEX_CONFIG}")
        print(f"  model_provider = {PROVIDER_NAME}")
        print(f"  model          = {args.model}")
        print("\nRestart Codex for changes to take effect.")


def cmd_logs(args):
    if LOGFILE.exists():
        subprocess.run(["tail", "-f", str(LOGFILE)])
    else:
        print(f"No logs found at {LOGFILE}")


def cmd_uninstall(args):
    """Stop proxy, restore config, remove package and install dir."""
    print("🗑  Uninstalling codex-bailian-proxy...")

    # 1. Stop proxy and restore config
    pid = _read_pid()
    if _is_running(pid):
        os.kill(pid, signal.SIGTERM)
        print(f"  ✓ Stopped proxy (PID {pid})")
    PIDFILE.unlink(missing_ok=True)

    _revert_config()

    # 2. Remove log
    LOGFILE.unlink(missing_ok=True)

    # 3. Uninstall pip package
    subprocess.run(
        [sys.executable, "-m", "pip", "uninstall", "-y", "codex-bailian-proxy"],
        capture_output=True,
    )
    print("  ✓ Removed pip package")

    # 4. Remove install directory
    if INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR)
        print(f"  ✓ Removed {INSTALL_DIR}")

    # 5. Handle sessions based on --keep-sessions flag
    if args.keep_sessions:
        print("  ✓ Preserved Codex sessions and history")
    else:
        sessions_dir = CODEX_CONFIG_DIR / "sessions"
        if sessions_dir.exists():
            shutil.rmtree(sessions_dir)
            print("  ✓ Removed Codex sessions")
        
        history_file = CODEX_CONFIG_DIR / "history.jsonl"
        if history_file.exists():
            history_file.unlink()
            print("  ✓ Removed history")
        
        session_index = CODEX_CONFIG_DIR / "session_index.jsonl"
        if session_index.exists():
            session_index.unlink()
            print("  ✓ Removed session index")

    print("\n✅ Uninstalled. Restart Codex to use original config.")


def main():
    parser = argparse.ArgumentParser(prog="codex-bailian", description="Codex ↔ Alibaba Bailian proxy")
    sub = parser.add_subparsers(dest="command")

    p_start = sub.add_parser("start", help="Start proxy and auto-configure Codex")
    p_start.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_start.add_argument("--host", default="127.0.0.1")
    p_start.add_argument("--upstream", default=None)
    p_start.add_argument("--api-key", default=None)
    p_start.add_argument("--model", default=None)

    p_stop = sub.add_parser("stop", help="Stop proxy and restore original Codex config")

    p_status = sub.add_parser("status", help="Show proxy and Codex config status")

    p_setup = sub.add_parser("setup", help="Only update Codex config (no proxy start)")
    p_setup.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_setup.add_argument("--model", default="qwen3.7-plus")

    p_logs = sub.add_parser("logs", help="Tail proxy logs")

    p_run = sub.add_parser("run", help="Run proxy in foreground (for debugging)")
    p_run.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_run.add_argument("--host", default="127.0.0.1")
    p_run.add_argument("--upstream", default=None)
    p_run.add_argument("--api-key", default=None)
    p_run.add_argument("--model", default=None)

    p_uninstall = sub.add_parser("uninstall", help="Stop proxy, restore config, remove everything")
    p_uninstall.add_argument("--keep-sessions", action="store_true", help="Preserve Codex sessions and history")

    args = parser.parse_args()

    if args.command == "start":
        cmd_start(args)
    elif args.command == "stop":
        cmd_stop(args)
    elif args.command == "status":
        cmd_status(args)
    elif args.command == "setup":
        cmd_setup(args)
    elif args.command == "logs":
        cmd_logs(args)
    elif args.command == "run":
        from .proxy import BailianProxyConfig, run_server
        config = BailianProxyConfig(upstream_url=args.upstream, api_key=args.api_key, model=args.model)
        run_server(config, host=args.host, port=args.port)
    elif args.command == "uninstall":
        cmd_uninstall(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
