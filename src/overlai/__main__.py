"""Command line entry point: the Daemon, the Client, and a diagnostic."""

import argparse
import sys

from . import ipc

# Not config: the Client runs on every press, and config imports httpx.
from .paths import CONFIG_PATH


def check(config_path: str) -> int:
    """Diagnose the selected Preset's Backend without needing the GUI."""
    from .chat import fetch_models
    from .config import load_config
    from .stream import describe_error

    config = load_config(config_path)
    preset = config.preset
    print(f"config:  {config_path}")
    print(f"preset:  {preset.name}")
    print(f"backend: {preset.base_url}")
    print(f"model:   {preset.model_id}")
    print("token:   " + ("set" if preset.api_key else "MISSING"))

    try:
        grouped = fetch_models(preset, timeout=config.timeout)
    except Exception as error:
        print(f"result:  {describe_error(error)}")
        return 1

    print(f"result:  reachable, {len(grouped)} usable models")
    quants = grouped.get(preset.model)
    if quants is None:
        print(f"warning: '{preset.model}' is not on the server")
        return 1
    if preset.quant and preset.quant not in quants:
        print(
            f"warning: quant '{preset.quant}' unavailable; "
            f"server has {', '.join(quants) or 'none'}"
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="overlai", description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="toggle",
        choices=["toggle", "show", "hide", "capture", "listen", "daemon", "check"],
        help=(
            "toggle is the summon hotkey, capture the capture hotkey, "
            "listen the listen hotkey"
        ),
    )
    parser.add_argument("--config", default=CONFIG_PATH, help="path to config.toml")
    args = parser.parse_args(argv)

    if args.command == "check":
        return check(args.config)

    if args.command == "daemon":
        from .daemon import run

        return run(args.config)

    try:
        reply = ipc.send(args.command)
    except TimeoutError:
        reply = "expired"
    except OSError:
        print(
            "overlai: no daemon listening. Start it with "
            "`systemctl --user start overlai` or `overlai daemon`.",
            file=sys.stderr,
        )
        return 1
    if reply == "expired":
        # Not "no daemon": it is there, just too slow, most likely swapped
        # out. It drops this press rather than act on it late.
        print(
            f"overlai: the daemon did not answer within "
            f"{ipc.HOTKEY_TIMEOUT:g}s, so this press was dropped. "
            "Logs: journalctl --user -u overlai",
            file=sys.stderr,
        )
        return 1
    print(reply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
