"""Sensors for the fingertip oximeter.

Readings are unavailable while the clip is disconnected, so graphs show gaps
instead of repeating the last value.
"""
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN

READINGS = (
    ("spo2", "spo2", "SpO2", PERCENTAGE, "mdi:lungs"),
    ("pulse", "pulse", "Pulse", "bpm", "mdi:heart-pulse"),
    ("perf_index", "perf_index", "Perfusion Index", PERCENTAGE, "mdi:waves"),
    ("battery", "battery", "Battery", PERCENTAGE, "mdi:battery"),
)


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [ReadingSensor(coordinator, entry, *r) for r in READINGS]
        + [ConnectionSensor(coordinator, entry)]
    )


class _Base(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator, entry, suffix, name):
        self.coordinator = coordinator
        self._attr_name = name
        self._attr_unique_id = f"{entry.unique_id or entry.entry_id}_{suffix}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, coordinator.address)})

    async def async_added_to_hass(self):
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, f"{DOMAIN}_{self.coordinator.entry_id}_update", self._update
            )
        )


class ReadingSensor(_Base):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, entry, source, suffix, name, unit, icon):
        super().__init__(coordinator, entry, suffix, name)
        self._source = source
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_available = False

    @callback
    def _update(self, source, data):
        if source == self._source:
            self._attr_native_value = data
            self._attr_available = True
        elif source == "disconnected":
            self._attr_native_value = None
            self._attr_available = False
        else:
            return
        self.async_write_ha_state()


class ConnectionSensor(_Base):
    def __init__(self, coordinator, entry):
        super().__init__(coordinator, entry, "connection", "Connection Status")

    @callback
    def _update(self, source, data):
        if source in ("connected", "disconnected"):
            self.async_write_ha_state()

    @property
    def native_value(self):
        return "Connected" if self.coordinator.connected else "Disconnected"

    @property
    def icon(self):
        return "mdi:bluetooth-connect" if self.coordinator.connected else "mdi:bluetooth-off"
