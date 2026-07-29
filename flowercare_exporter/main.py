import argparse
import asyncio
import logging
import os
import sys

import gi
import gi.events  # type: ignore

from miflora.metrics import Exporter

gi.require_version("Gio", "2.0")

from miflora.bluez import MiFlora, MiFloraManager

from .console import Console
from .graphite import Graphite
from .prometheus import PushGateway

log = logging.getLogger(__name__)


def _get_alias_mapping(args: argparse.Namespace) -> dict[str, str]:
    return dict(alias_s.split("=", 1) for alias_s in args.alias)


def _should_skip(address: str, args: argparse.Namespace, alias_mapping: dict[str, str], seen: set[str]) -> bool:
    if address in seen:
        log.info("Not connecting to %s (already handled)", address)
        return True
    if any(pattern in address for pattern in args.ignore):
        log.info("Not connecting to %s (ignored)", address)
        return True
    if args.only_alias and address not in alias_mapping:
        log.info("Not connecting to %s (only connecting to aliased devices)", address)
        return True
    return False


async def metrics(args: argparse.Namespace) -> None:
    metrics_received: set[str] = set()
    exporters: list[Exporter] = [Console()]

    if args.graphite_url:
        exporters.append(Graphite(args.graphite_url, os.getenv("METRICS_USER"), os.getenv("METRICS_PASSWORD")))

    if args.prometheus_url:
        exporters.append(PushGateway(args.prometheus_url, os.getenv("METRICS_USER"), os.getenv("METRICS_PASSWORD")))

    async def export_metrics(miflora: MiFlora) -> None:
        firmwarebattery = await miflora.read_firmware_battery()
        await asyncio.gather(*(exporter.send_battery(firmwarebattery) for exporter in exporters))

        sensordata = await miflora.read_sensor()
        await miflora.disconnect()
        metrics_received.add(miflora.address)
        await asyncio.gather(*(exporter.send_sensor(sensordata) for exporter in exporters))

    alias_mapping = _get_alias_mapping(args)
    mifloramanager = MiFloraManager(alias_mapping)
    await mifloramanager.setup_adapter()
    try:
        async with asyncio.timeout(args.timeout):
            async for miflora in mifloramanager.scan_mifloras():
                log.debug("Added %s", miflora)
                if _should_skip(miflora.address, args, alias_mapping, metrics_received):
                    continue
                if await miflora.connect():
                    await miflora.wait_for_services()
                    log.debug("Services discovered for %s", miflora)
                    await export_metrics(miflora)
                    if args.only_alias and len(metrics_received) == len(alias_mapping):
                        log.info("All metrics received")
                        return
    except TimeoutError:
        log.info("Received data from %d MiFloras!", len(metrics_received))


async def blink(args: argparse.Namespace) -> None:
    blinked: set[str] = set()
    alias_mapping = _get_alias_mapping(args)
    mifloramanager = MiFloraManager(alias_mapping)
    await mifloramanager.setup_adapter()
    try:
        async with asyncio.timeout(args.timeout):
            async for miflora in mifloramanager.scan_mifloras():
                if _should_skip(miflora.address, args, alias_mapping, blinked):
                    continue
                if await miflora.connect():
                    await miflora.wait_for_services()
                    await miflora.blink()
                    log.debug("Blinked %s", miflora)
                    blinked.add(miflora.address)
                    if args.only_alias and len(blinked) == len(alias_mapping):
                        log.info("All devices blinked")
                        return
    except TimeoutError:
        log.info("Blinked %d MiFloras!", len(blinked))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="flowercare_exporter",
        description="Miflora plant sensor exporter",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-g", "--graphite-url", type=str, required=False, help="Post Metrics to Graphite Metrics URL")
    parser.add_argument(
        "-p", "--prometheus-url", type=str, required=False, help="Post Metrics to Prometheus Pushgateway URL"
    )
    parser.add_argument(
        "-l",
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="log level; one of: CRITICAL, ERROR, WARNING, INFO, DEBUG",
        default="WARNING",
    )
    parser.add_argument(
        "-a",
        "--alias",
        default=[],
        type=str,
        action="append",
        help="Set aliases for specified device (e.g.: C4:7C:8D:XX:YY:ZZ=Bromeliad). Can be repeated",
    )
    parser.add_argument(
        "-i",
        "--ignore",
        default=[],
        type=str,
        action="append",
        help="Ignore MAC address matching this string. Can be repeated",
    )
    parser.add_argument("-t", "--timeout", type=int, default=60, help="Scan timeout in seconds")
    parser.add_argument(
        "-o",
        "--only-alias",
        action="store_true",
        help="Only connect to aliased devices",
    )

    subparsers = parser.add_subparsers(
        title="subcommands", required=True, dest="command", description="valid subcommands", help="Operation mode"
    )
    subparsers.add_parser("metrics")
    subparsers.add_parser("blink")
    args = parser.parse_args(sys.argv[1:])

    logging.basicConfig(
        level=args.log_level,
        format=("%(asctime)s %(levelname)-8s %(message)s" if sys.stdout.isatty() else "%(levelname)-8s %(message)s"),
    )
    policy = gi.events.GLibEventLoopPolicy()
    mainloop = policy.get_event_loop()

    try:
        mainloop.run_until_complete(blink(args) if args.command == "blink" else metrics(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
