"""DE BLE Fingertip Oximeter integration."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.components import bluetooth

from .const import (
    DOMAIN,
    DEVICE_MANUFACTURER,
    DEVICE_MODEL,
    SCAN_INTERVAL,
)
from .pulseox_ble import PulseOximeter

_LOGGER = logging.getLogger(__name__)
_LOGGER.setLevel(logging.WARNING)

PLATFORMS = ["sensor"]

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up DE BLE Fingertip Oximeter from a config entry."""
    address = entry.data[CONF_ADDRESS]
    
    coordinator = PulseOxCoordinator(hass, address, entry.entry_id)
    await coordinator.async_setup()
    
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    @callback
    def _device_seen(
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        """Мгновенная реакция на появление пульсометра."""
        _LOGGER.debug("Пульсометр %s обнаружен, запускаю подключение...", address)
        # Немедленно запускаем подключение, не ждем интервала
        hass.async_create_task(coordinator.async_connect_now())

    # Регистрируем callback на все время работы интеграции
    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _device_seen,
            {"address": address, "connectable": True},
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
    )
    
    async def _async_shutdown(event):
        await coordinator.async_shutdown()
    
    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_shutdown)
    )
    
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    
    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    
    if unload_ok:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_shutdown()
    
    return unload_ok

async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the DE BLE Fingertip Oximeter integration."""
    hass.data.setdefault(DOMAIN, {})
    return True

class PulseOxCoordinator:
    """Coordinator for Fingertip Oximeter BLE."""
    
    def __init__(self, hass: HomeAssistant, address: str, entry_id: str) -> None:
        """Initialize coordinator."""
        self.hass = hass
        self.address = address
        self.entry_id = entry_id
        self.device: PulseOximeter | None = None
        self._connected = False
        self._spo2 = 0
        self._pulse = 0
        self._perf_index = 0.0
        self._battery = 0.0
        self._cancel_scan: callable | None = None
        self._connecting = False
        self._shutdown = False
        
    async def async_setup(self) -> None:
        """Set up coordinator."""
        self.device = PulseOximeter(self.address)
        self.device.set_callback(self._handle_update)
        
        await self._register_device()
        
        self._cancel_scan = async_track_time_interval(
            self.hass, self._try_connect, SCAN_INTERVAL
        )
        
        # Не делаем сразу несколько попыток, полагаемся на callback
        
    async def async_connect_now(self) -> None:
        """Немедленная попытка подключения при появлении устройства."""
        if self._connected or self._connecting or self._shutdown:
            return

        self._connecting = True
        _LOGGER.debug("Немедленное подключение к %s", self.address)
        
        try:
            # Отменяем следующий плановый скан, чтобы не мешал
            if self._cancel_scan:
                self._cancel_scan()
                self._cancel_scan = None

            if self.device:
                success = await self._connect_best()
                if not success:
                    self._connecting = False
                    # Если не вышло, перезапускаем плановое сканирование
                    self._restart_periodic_scan()
                # Если успешно, _connecting сбросится в _handle_update
        except Exception as e:
            _LOGGER.debug("Немедленное подключение не удалось: %s", e)
            self._connecting = False
            self._restart_periodic_scan()

    async def _connect_best(self) -> bool:
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            return False
        self.device.ble_device = ble_device
        return await self.device.async_connect()

    def _restart_periodic_scan(self) -> None:
        """Перезапустить плановое сканирование."""
        from homeassistant.helpers.event import async_track_time_interval
        
        if self._shutdown:
            return
            
        if not self._cancel_scan:
            self._cancel_scan = async_track_time_interval(
                self.hass, self._try_connect, SCAN_INTERVAL
            )
        
    async def _register_device(self) -> None:
        """Register device in device registry."""
        device_registry = dr.async_get(self.hass)
        device_registry.async_get_or_create(
            config_entry_id=self.entry_id,
            identifiers={(DOMAIN, self.address)},
            name="Pulse Oximeter",
            manufacturer=DEVICE_MANUFACTURER,
            model=DEVICE_MODEL,
            connections={(dr.CONNECTION_BLUETOOTH, self.address)},
        )
    
    @callback
    def _handle_update(self, source: str, data: Any) -> None:
        """Handle updates from device."""
        if source == "spo2":
            self._spo2 = data
            async_dispatcher_send(
                self.hass, f"{DOMAIN}_{self.entry_id}_update", "spo2", data
            )
        elif source == "pulse":
            self._pulse = data
            async_dispatcher_send(
                self.hass, f"{DOMAIN}_{self.entry_id}_update", "pulse", data
            )
        elif source == "perf_index":
            self._perf_index = data
            async_dispatcher_send(
                self.hass, f"{DOMAIN}_{self.entry_id}_update", "perf_index", data
            )
        elif source == "battery":
            self._battery = data
            async_dispatcher_send(
                self.hass, f"{DOMAIN}_{self.entry_id}_update", "battery", data
            )
        elif source == "connected":
            self._connected = True
            self._connecting = False
            async_dispatcher_send(
                self.hass, f"{DOMAIN}_{self.entry_id}_update", "connected", None
            )
        elif source == "disconnected":
            self._connected = False
            self._connecting = False
            self._restart_periodic_scan()
            # НЕ обнуляем данные! Только отправляем статус
            async_dispatcher_send(
                self.hass, f"{DOMAIN}_{self.entry_id}_update", "disconnected", None
            )
    
    async def _try_connect(self, now=None) -> None:
        """Try to connect to device (плановое сканирование)."""
        if self._shutdown or self._connected or self._connecting:
            return
            
        self._connecting = True
        
        try:
            if self.device:
                success = await self._connect_best()
                if not success:
                    self._connecting = False
        except Exception:
            self._connecting = False
    
    async def async_shutdown(self) -> None:
        """Shutdown coordinator."""
        self._shutdown = True
        
        if self._cancel_scan:
            self._cancel_scan()
            self._cancel_scan = None
        
        if self.device:
            if self.device.connected:
                await self.device.async_disconnect()
            self.device = None
    
    @property
    def spo2(self) -> int:
        """Current SpO2."""
        return self._spo2
    
    @property
    def pulse(self) -> int:
        """Current pulse."""
        return self._pulse
    
    @property
    def perf_index(self) -> float:
        """Current perfusion index."""
        return self._perf_index
    
    @property
    def battery(self) -> float:
        """Current battery level."""
        return self._battery
    
    @property
    def connected(self) -> bool:
        """Connection status."""
        return self._connected
