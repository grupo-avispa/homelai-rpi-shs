"""HomeLAI Vosk: a Wyoming speech-to-text server.

Home Assistant (and the HomeLAI stack) adds it like any other Wyoming STT server. It transcribes
with the Vosk model of the language the pipeline asks for, limited to the phrases built from the
names of the Home Assistant entities when it can read them.

    homelai-wyoming-vosk --hass-url http://127.0.0.1:8123 --hass-token-file /secrets/hass-token
"""

import argparse
import asyncio
import logging
import os
import sys
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from wyoming.info import AsrModel, AsrProgram, Attribution, Info
from wyoming.server import AsyncServer, AsyncTcpServer

from ..config import HomeAssistantConfig
from ..ha_api import HomeAssistantManager
from .handler import VoskEventHandler
from .languages import Languages

_LOGGER = logging.getLogger("homelai_rpi.wyoming_stt")

# The repository root (or /app in the image): models/vosk and config/ are there by default
_ROOT = Path(__file__).resolve().parents[3]

PROGRAM_NAME = "homelai-vosk"


def _version() -> str:
    try:
        return version("homelai_rpi")
    except PackageNotFoundError:
        return "0.0.0"


def build_info(languages: Languages) -> Info:
    """What the server tells clients on ``describe``: one model per language."""
    return Info(
        asr=[
            AsrProgram(
                name=PROGRAM_NAME,
                description="Vosk with HomeLAI grammars from Home Assistant names",
                attribution=Attribution(
                    name="grupo-avispa", url="https://github.com/grupo-avispa/homelai-rpi-shs"
                ),
                installed=True,
                version=_version(),
                models=[
                    AsrModel(
                        name=Path(path).name,
                        description=Path(path).name,
                        attribution=Attribution(
                            name="Alpha Cephei", url="https://alphacephei.com/vosk/models"
                        ),
                        installed=True,
                        version=None,
                        languages=[code],
                    )
                    for code, path in sorted(languages.models.items())
                ],
            )
        ]
    )


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="homelai-wyoming-vosk", description="Wyoming speech-to-text server with Vosk"
    )
    parser.add_argument("--uri", default="tcp://0.0.0.0:10300", help="unix:// or tcp:// (default: %(default)s)")
    parser.add_argument(
        "--models-dir", default=str(_ROOT / "models" / "vosk"),
        help="Folder with the Vosk models, one vosk-model-*-<lang>-* folder each (default: %(default)s)",
    )
    parser.add_argument(
        "--config-dir", default=str(_ROOT / "config"),
        help="Folder with names.json, grammar_templates/ and grammars_default/ (default: %(default)s)",
    )
    parser.add_argument(
        "--language", default=os.getenv("VOSK_LANGUAGE", "es"),
        help="Language when the client names none or one without a model (default: %(default)s)",
    )
    parser.add_argument(
        "--preload-language", action="append", default=[],
        help="Load this language's model at start; repeatable (the default language always is)",
    )
    parser.add_argument(
        "--hass-url", default=os.getenv("HA_URL", "http://127.0.0.1:8123"),
        help="Home Assistant, to read the entity names (env HA_URL; default: %(default)s)",
    )
    parser.add_argument(
        "--hass-token-file", default=os.getenv("HA_TOKEN_FILE", ""),
        help="File with a Home Assistant access token, read again until it works (env HA_TOKEN_FILE)",
    )
    parser.add_argument(
        "--hass-timeout", type=int, default=int(os.getenv("HA_TIMEOUT", "10")),
        help="Seconds to wait for Home Assistant (env HA_TIMEOUT; default: %(default)s)",
    )
    parser.add_argument(
        "--refresh-seconds", type=float, default=300,
        help="Read the names from Home Assistant again this often (default: %(default)s)",
    )
    parser.add_argument(
        "--no-grammar", action="store_true",
        help="Recognize any sentence; do not read names from Home Assistant",
    )
    parser.add_argument(
        "--zeroconf", nargs="?", const=PROGRAM_NAME,
        help=f"Announce the server over mDNS, with an optional name (default: {PROGRAM_NAME})",
    )
    parser.add_argument("--debug", action="store_true", help="Log debug messages (the phrases, too)")
    # The token is read from the environment only (HA_TOKEN): an argument would show in `ps`.
    return parser.parse_args(argv)


async def main(argv=None) -> None:
    args = parse_args(argv)
    logging.getLogger().setLevel(logging.DEBUG if args.debug else logging.INFO)

    home_assistant = None
    if not args.no_grammar:
        ha_config = HomeAssistantConfig(
            url=args.hass_url.rstrip("/"), token_file=args.hass_token_file, timeout=args.hass_timeout
        )
        if ha_config.token or ha_config.token_file:
            home_assistant = HomeAssistantManager(ha_config)
        else:
            _LOGGER.warning("No HA_TOKEN or --hass-token-file: any sentence (no grammar)")

    languages = Languages(args.models_dir, args.config_dir, home_assistant, use_grammar=not args.no_grammar)
    if not languages.models:
        sys.exit(f"No Vosk models in {args.models_dir} (vosk-model-*-<lang>-* folders)")

    default_language = languages.resolve(args.language)
    if default_language is None:
        sys.exit(
            f"No Vosk model for the default language {args.language!r} in {args.models_dir}; "
            f"there are: {', '.join(languages.codes)}"
        )
    _LOGGER.info("Languages: %s (default %s)", ", ".join(languages.codes), default_language)

    preload = [default_language]
    for value in args.preload_language:
        code = languages.resolve(value)
        if code is None:
            _LOGGER.warning("No Vosk model to preload for %r", value)
        elif code not in preload:
            preload.append(code)

    refresh = asyncio.create_task(languages.refresh_forever(args.refresh_seconds))
    for code in preload:
        await languages.model(code)

    server = AsyncServer.from_uri(args.uri)
    if args.zeroconf:
        if not isinstance(server, AsyncTcpServer):
            sys.exit("--zeroconf needs a tcp:// --uri")
        from wyoming.zeroconf import HomeAssistantZeroconf

        host = None if server.host in ("", "0.0.0.0") else server.host  # detect the address to announce
        await HomeAssistantZeroconf(name=args.zeroconf, port=server.port, host=host).register_server()
        _LOGGER.info("Announced over zeroconf as %s", args.zeroconf)

    _LOGGER.info("Ready on %s", args.uri)
    try:
        await server.run(partial(VoskEventHandler, build_info(languages), languages, default_language))
    finally:
        refresh.cancel()


def run() -> None:
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
