"""Async Python library for Fingertip Oximeter."""

import asyncio
import logging
from typing import Optional, Callable, Any, Union

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection, BleakClientWithServiceCache

from .decoder import Decoder, command

_LOGGER = logging.getLogger(__name__)
_LOGGER.setLevel(logging.WARNING)

# UUIDs из вашего ESPHome конфига
PULSEOX_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
PULSEOX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

class PulseOximeter:
    """Fingertip Oximeter interface."""
    
    def __init__(self, address_or_ble_device: Union[str, BLEDevice]):
        """Initialize pulse oximeter with address or BLEDevice."""
        if isinstance(address_or_ble_device, BLEDevice):
            self.address = address_or_ble_device.address
            self.ble_device = address_or_ble_device
        else:
            self.address = address_or_ble_device
            self.ble_device = None
            
        self.client: Optional[BleakClientWithServiceCache] = None
        self._spo2: int = 0
        self._pulse: int = 0
        self._perf_index: float = 0.0
        self._battery: int = 0
        self._callback: Optional[Callable[[str, Any], None]] = None
        self._disconnect_called = False
        self._decoder = Decoder()
        self._packets = 0
        
    def set_callback(self, callback: Callable[[str, Any], None]) -> None:
        """Set callback for data updates."""
        self._callback = callback
        
    def _notification_handler(self, sender: int, data: bytearray) -> None:
        """Handle incoming notifications."""
        self._packets += 1
        _LOGGER.debug("Raw %s: %s", self._packets, bytes(data).hex())
        for source, value in self._decoder.feed(data):
            if self._callback:
                self._callback(source, value)

    def _disconnected_callback(self, client: BleakClient) -> None:
        """Handle disconnection."""
        _LOGGER.debug("Device %s disconnected", self.address)
        self.client = None
        if self._callback and not self._disconnect_called:
            self._callback("disconnected", None)
    
    async def async_connect(self) -> bool:
        """Connect to fingertip oximeter and enable notifications."""
        if self.client and self.client.is_connected:
            return True
            
        self._disconnect_called = False
        
        try:
            if not self.ble_device:
                self.ble_device = await BleakScanner.find_device_by_address(
                    self.address, timeout=3.0
                )
                if not self.ble_device:
                    _LOGGER.debug("Device %s not found", self.address)
                    return False
            
            _LOGGER.debug("Connecting to %s", self.address)
            
            # Используем establish_connection из bleak-retry-connector
            self.client = await establish_connection(
                BleakClientWithServiceCache,
                self.ble_device,
                self.address,
                self._disconnected_callback,
                max_attempts=3,
                use_services_cache=True,
            )
            
            self._decoder = Decoder()
            self._packets = 0
            # Подписываемся на уведомления
            await self.client.start_notify(
                PULSEOX_CHAR_UUID,
                self._notification_handler
            )
            
            _LOGGER.debug("Connected to %s", self.address)
            
            if self._callback:
                self._callback("connected", None)

            # Some OxySmart clips stay silent until live data is requested.
            await asyncio.sleep(4)
            if not self._decoder.frames and self.client and self.client.is_connected:
                _LOGGER.debug("No data yet, requesting live readings")
                try:
                    await self.client.write_gatt_char(
                        "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
                        command(0x84, 0x01),
                        response=False,
                    )
                except Exception as err:
                    _LOGGER.debug("Request failed: %s", err)

            return True
            
        except Exception as e:
            _LOGGER.debug("Connection failed: %s", e)
            self.client = None
            return False
    
    async def async_disconnect(self) -> None:
        """Disconnect from fingertip oximeter."""
        self._disconnect_called = True
        if self.client and self.client.is_connected:
            try:
                await self.client.stop_notify(PULSEOX_CHAR_UUID)
                await self.client.disconnect()
            except Exception:
                pass
            finally:
                self.client = None
                if self._callback:
                    self._callback("disconnected", None)
    
    @property
    def spo2(self) -> int:
        """Current SpO2 value (%)."""
        return self._spo2
    
    @property
    def pulse(self) -> int:
        """Current pulse rate (BPM)."""
        return self._pulse
    
    @property
    def perf_index(self) -> float:
        """Current perfusion index (%)."""
        return self._perf_index
    
    @property
    def battery(self) -> float:
        """Current battery level (%)."""
        return (self._battery / 3.0) * 100.0 if self._battery > 0 else 0
    
    @property
    def connected(self) -> bool:
        """Connection status."""
        return self.client is not None and self.client.is_connected
    
    @staticmethod
    async def discover_devices(timeout: float = 5.0) -> list[BLEDevice]:
        """Discover nearby pulse oximeters."""
        devices = []
        
        def detection_callback(device: BLEDevice, advertisement_data):
            if advertisement_data and advertisement_data.service_uuids:
                if PULSEOX_SERVICE_UUID in advertisement_data.service_uuids:
                    devices.append(device)
        
        scanner = BleakScanner(detection_callback)
        await scanner.start()
        await asyncio.sleep(timeout)
        await scanner.stop()
        
        return devices
