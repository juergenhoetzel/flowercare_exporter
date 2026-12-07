import asyncio
import logging
from typing import Any, AsyncIterator, Callable

import gi

from .metrics import MiFloraFirmwareBattery, MiFloraSensor

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # type: ignore

MIFLORA_UUID = "0000fe95-0000-1000-8000-00805f9b34fb"
log = logging.getLogger(__name__)


def _error_handler(prefix: str):
    return lambda __obj__, error, __userdata__: log.error("%s error: %s", prefix, error.message)


class MiFlora:
    _connect_lock = asyncio.Lock()  # prevent concurrent connections
    _device_proxy: Gio.DBusInterface
    _firmware_battery_proxy: Gio.DBusInterface
    _device_mode_proxy: Gio.DBusInterface
    _sensor_proxy: Gio.DBusInterface

    def __str__(self) -> str:
        return f"{self.alias} ({self.address})"

    def __init__(self, object_path: str, alias: str, address: str, rssi: float):
        self.object_path = object_path
        self.alias = alias
        self.address = address
        self.rssi = rssi
        self._services_resolved = False
        self._services_discovered = asyncio.Event()

    async def connect(self) -> bool:
        """Connect async to the device."""
        async with MiFlora._connect_lock:
            try:
                log.debug("Starting connection to %s", self)
                await self._device_proxy.call(
                    "Connect",
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                )
                return True
            except GLib.Error as err:
                log.warning("Failed to connect to %s: %s", self, err)
            return False

    async def disconnect(self) -> None:
        await self._device_proxy.call(
            "Disconnect",
            None,
            Gio.DBusCallFlags.NONE,
            -1,
        )

    def _gatt_proxies_ready(self) -> bool:
        """True when all required GATT characteristic proxies are bound."""
        return all(
            getattr(self, attr, None) is not None
            for attr in ("_firmware_battery_proxy", "_device_mode_proxy", "_sensor_proxy")
        )

    async def wait_for_services(self) -> None:
        """Wait until GATT services are resolved and characteristic proxies are bound."""
        await self._services_discovered.wait()

    async def blink(self) -> None:
        await self._device_mode_proxy.call(
            "WriteValue",
            GLib.Variant(
                "(aya{sv})",
                (
                    b"\xfd\xff",
                    {},
                ),
            ),
            Gio.DBusCallFlags.NONE,
            -1,
        )

    async def read_firmware_battery(self) -> MiFloraFirmwareBattery:
        val = (
            await self._firmware_battery_proxy.call(
                "ReadValue",
                GLib.Variant("(a{sv})", ({},)),
                Gio.DBusCallFlags.NONE,
                -1,
            )
        ).unpack()[0]
        batt = val[0]
        firmware = bytes(val[2:]).decode()
        return MiFloraFirmwareBattery(batt, firmware, self.alias, self.address, self.rssi)

    async def read_sensor(self) -> MiFloraSensor:
        await self._device_mode_proxy.call(
            "WriteValue",
            GLib.Variant(
                "(aya{sv})",
                (
                    b"\xa0\x1f",
                    dict(),
                ),
            ),
            Gio.DBusCallFlags.NONE,
            -1,
        )
        log.info("Changed to real time data mode: %s", self.alias)
        val = (
            await self._sensor_proxy.call(
                "ReadValue",
                GLib.Variant("(a{sv})", (dict(),)),
                Gio.DBusCallFlags.NONE,
                -1,
            )
        ).unpack()[0]

        log.debug("Got bytes from %s real time data: %s", self.alias, bytes(val).hex())
        if len(val) == 16:
            temp_celsius = int.from_bytes(val[0:2], byteorder="little") / 10
            brightness_lux = int.from_bytes(val[3:7], byteorder="little")
            moisture_percent = val[7]
            soil_conductivity = int.from_bytes(val[8:10], byteorder="little")
            return MiFloraSensor(
                temp_celsius,
                brightness_lux,
                soil_conductivity,
                moisture_percent,
                self.alias,
                self.address,
                self.rssi,
            )
        raise ValueError(f"Invalid data length {len(val)} read from {self.alias}: {bytes(val).hex()}")


class MiFloraManager:
    mifloras: dict[str, MiFlora]

    def _get_matching_miflora(self, dbus_object: Gio.DBusObject) -> MiFlora | None:
        object_path = dbus_object.get_object_path()
        for device_object_path, miflora in self.mifloras.items():
            if object_path.startswith(device_object_path):
                return miflora
        return None

    def __init__(
        self,
        alias_mapping: dict[str, str],
        removed_cb: Callable[[MiFlora], None] = lambda miflora: log.debug("%s vanished", miflora),
    ):
        self.mifloras = {}
        self.alias_mapping = alias_mapping
        self._removed_cb = removed_cb
        self._bluez_object_manager = Gio.DBusObjectManagerClient.new_for_bus_sync(
            Gio.BusType.SYSTEM,
            Gio.DBusObjectManagerClientFlags.DO_NOT_AUTO_START,
            "org.bluez",
            "/",
            None,
            None,
            None,
        )
        self._bluez_object_manager.connect("interface-proxy-properties-changed", self._properties_changed)
        self._bluez_object_manager.connect("object-removed", self._object_removed)

    async def setup_adapter(self) -> None:
        adapters = [
            object for object in self._bluez_object_manager.get_objects() if object.get_interface("org.bluez.Adapter1")
        ]
        if not adapters:
            raise RuntimeError("No bluez adapters found! start bluetooth service!")
        adapter = adapters[0]
        adapter_proxy = adapter.get_interface("org.bluez.Adapter1")
        adapter_props_proxy = adapter.get_interface("org.freedesktop.DBus.Properties")
        if not (adapter_proxy and adapter_props_proxy):
            raise RuntimeError("No usable bluez adapters found!")
        # Ensure Adapter is powered on
        adapter_props_proxy.Set(  # type: ignore
            "(ssv)", "org.bluez.Adapter1", "Powered", GLib.Variant.new_boolean(True)
        )
        log.debug("Using adapter %s", adapter.get_object_path())
        # Prefer MiFlora address prefix while scanning
        try:
            await adapter_proxy.call(  # type: ignore
                "SetDiscoveryFilter",
                GLib.Variant(
                    "(a{sv})",
                    ({"Pattern": GLib.Variant.new_string("C4:7C:8D")},),
                ),
                Gio.DBusCallFlags.NONE,
                -1,
            )
        except GLib.Error as err:
            raise RuntimeError(f"Failed to SetDiscoveryFilter: {err}") from err
        self._adapter_proxy = adapter_proxy
        self._adapter_props_proxy = adapter.get_interface("org.freedesktop.DBus.Properties")
        await self.set_discovery()

    async def scan_mifloras(self) -> AsyncIterator[MiFlora]:
        queue: asyncio.Queue[MiFlora] = asyncio.Queue()

        def _object_added(__ignored_client__: Any, dbus_object: Gio.DBusObject) -> None:
            object_path = dbus_object.get_object_path()
            if (
                dbus_object.get_interface("org.bluez.Device1")
                and (props_proxy := dbus_object.get_interface("org.freedesktop.DBus.Properties"))
                and (device_proxy := dbus_object.get_interface("org.bluez.Device1"))
            ):
                uuids = props_proxy.Get(  # type: ignore
                    "(ss)",
                    "org.bluez.Device1",
                    "UUIDs",
                )

                if MIFLORA_UUID in uuids:
                    address = props_proxy.Get("(ss)", "org.bluez.Device1", "Address")  # type: ignore
                    log.info("Miflora found: %s", address)
                    if alias := self.alias_mapping.get(address):
                        props_proxy.Set("(ssv)", "org.bluez.Device1", "Alias", GLib.Variant.new_string(alias))  # type: ignore
                    else:
                        alias = props_proxy.Get("(ss)", "org.bluez.Device1", "Alias")  # type: ignore
                    rssi = props_proxy.Get("(ss)", "org.bluez.Device1", "RSSI")  # type: ignore
                    miflora = MiFlora(object_path, alias, address, rssi)
                    miflora._device_proxy = device_proxy
                    self.mifloras[object_path] = miflora
                    queue.put_nowait(miflora)
            elif dbus_object.get_interface("org.bluez.GattCharacteristic1"):
                self._gatt_handler(dbus_object)

        self._bluez_object_manager.connect("object-added", _object_added)
        while miflora := await queue.get():
            yield miflora

    async def set_discovery(self, on: bool = True) -> bool:
        method = "StartDiscovery" if on else "StopDiscovery"
        try:
            await self._adapter_proxy.call(method, None, Gio.DBusCallFlags.NO_AUTO_START, 500)  # type: ignore
            return True
        except GLib.Error as error:
            log.warning("%s: %s", method, error.message)
        return False

    def _object_removed(self, __client__: Any, dbus_object: Gio.DBusObject) -> None:
        object_path = dbus_object.get_object_path()
        if miflora := self.mifloras.pop(object_path, None):
            self._removed_cb(miflora)

    def _try_mark_services_ready(self, miflora: MiFlora) -> None:
        """Signal readiness only once ServicesResolved and all GATT proxies are in place."""
        if miflora._services_resolved and miflora._gatt_proxies_ready():
            miflora._services_discovered.set()

    def _bind_existing_gatt(self, miflora: MiFlora) -> None:
        """Bind GATT characteristics already present under the device path."""
        for dbus_object in self._bluez_object_manager.get_objects():
            path = dbus_object.get_object_path()
            if path.startswith(miflora.object_path) and dbus_object.get_interface(
                "org.bluez.GattCharacteristic1"
            ):
                self._gatt_handler(dbus_object)

    def _gatt_handler(self, dbus_object: Gio.DBusObject) -> None:
        if miflora := self._get_matching_miflora(dbus_object):
            props_proxy = dbus_object.get_interface("org.freedesktop.DBus.Properties")
            gatt_char_proxy = dbus_object.get_interface("org.bluez.GattCharacteristic1")
            uuid = props_proxy.Get("(ss)", "org.bluez.GattCharacteristic1", "UUID")  # type: ignore
            match uuid:
                case "00001a02-0000-1000-8000-00805f9b34fb":  # FIRMWARE_BATTERY
                    miflora._firmware_battery_proxy = gatt_char_proxy
                case "00001a00-0000-1000-8000-00805f9b34fb":  # DEVICE_MODE
                    miflora._device_mode_proxy = gatt_char_proxy
                case "00001a01-0000-1000-8000-00805f9b34fb":  # SENSORS
                    miflora._sensor_proxy = gatt_char_proxy
            self._try_mark_services_ready(miflora)

    def _properties_changed(
        self,
        _client: Any,
        dbus_object: Gio.DBusObject,
        _interface_proxy: Any,
        changed_properties_variant: GLib.Variant,
        _invalidated_properties_variant: Any,
    ) -> None:
        object_path = dbus_object.get_object_path()
        changed_properties = changed_properties_variant.unpack()
        if miflora := self._get_matching_miflora(dbus_object):
            if "ServicesResolved" in changed_properties:
                if changed_properties["ServicesResolved"]:
                    log.debug("Services discovered: %s, changed properties %s", object_path, changed_properties)
                    miflora._services_resolved = True
                    # Characteristics may already exist (or arrive via object-added); bind any present ones.
                    self._bind_existing_gatt(miflora)
                    self._try_mark_services_ready(miflora)
                else:
                    miflora._services_resolved = False
                    miflora._services_discovered.clear()
        elif MIFLORA_UUID in changed_properties.get("ServiceData", {}):
            log.debug(
                "Removing already discovered MiFlora %s (previous session?), to rediscover services",
                object_path,
            )  # New devices are found using _object_added callback
            self._adapter_proxy.RemoveDevice(  # type: ignore
                "(o)",
                object_path,
                result_handler=lambda __obj__, __res__, __user__: log.debug("Removed %s", object_path),
                error_handler=_error_handler("Remove Device"),
            )
