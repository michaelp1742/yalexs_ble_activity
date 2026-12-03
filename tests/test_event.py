"""Tests for the Yale Access Bluetooth Activity log record events and event entity."""

from dataclasses import dataclass
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self
from unittest.mock import Mock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_mock_service,
)
from pytest_homeassistant_custom_component.typing import WebSocketGenerator
from yalexs_ble_activity_log import (
    Brand,
    CodeAdded,
    CodeAddedv2,
    CredentialAdded,
    KeypadInfo,
    LockStatus,
    LogRecord,
    OpCode,
    parse_log_event_packet,
)

from custom_components.yalexs_ble_activity.activity import Activity, activity_for
from custom_components.yalexs_ble_activity.const import (
    DOMAIN,
    EVENT_LOG_RECORD,
    EVENT_TYPE_WORDS,
    EVENT_TYPES,
    LOCK_STATE_WORDS,
    OWNER_DOMAIN,
)
from custom_components.yalexs_ble_activity.models import LOCK_MODELS
from homeassistant.components.automation import DOMAIN as AUTOMATION_DOMAIN
from homeassistant.components.config import device_registry as config_device_registry
from homeassistant.components.event import ATTR_EVENT_TYPE, ATTR_EVENT_TYPES
from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
from homeassistant.const import ATTR_FRIENDLY_NAME, EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from . import (
    ADDRESS,
    ALIRO_SLOT_2_UNLOCKED,
    ALL_CODES_DELETED,
    AUGUST_DEADBOLT_JAM,
    AUGUST_LOCK_OPERATION_BLAME_PIN_RF_ID,
    AUGUST_MATTER_EVENT,
    AUTO_RELOCK_LOCKED,
    AUTO_RELOCK_SECUREMODE,
    BATTERY_INFO,
    BCM_TEST,
    CODE_ADDED_SLOT_5,
    CODE_ADDED_V2_SLOT_4,
    CODE_DELETED_SLOT_5,
    CODE_DELETED_V2_SLOT_260,
    CODE_OPERATION_SLOT_1,
    CODE_OPERATION_SLOT_FFEE,
    CREDENTIAL_ADDED_RF_SLOT_7,
    CREDENTIAL_ADDED_RF_SLOT_7_LOCKED,
    CREDENTIAL_ADDED_TYPE_3_SLOT_7,
    CREDENTIAL_DELETED_RF_SLOT_7,
    CREDENTIAL_DELETED_TYPE_3_SLOT_7,
    CREDENTIAL_TYPE_3_SLOT_2_UNLOCKED,
    DIALOG_REBOOT,
    DOOR_AJAR,
    DOOR_CLOSED,
    DOOR_OPENED,
    DOOR_UNKNOWN,
    DPS_INFO,
    END_OF_LOG,
    END_OF_LOG_DIRTY,
    ENTITY_ID,
    FACE_SLOT_2_UNLOCKED,
    FACTORY_RESET,
    FINGER_SLOT_2_UNLOCKED,
    HOMEKEY_OPERATION,
    HOMEKEY_OPERATION_LOCKED,
    INSIDE_BUTTON_LOCKED,
    INSIDE_DOOR_PIN_SLOT_3_UNLOCKED,
    KEYPAD_BUTTON_LOCKED,
    KEYPAD_CLOSE,
    KEYPAD_INFO,
    KEYPAD_OPEN,
    KEYPAD_WRONG_CODE,
    LOCAL_EVENT_NOTIFICATION,
    MANUAL_UNLOCKED,
    MATTER_MESSAGE,
    NO_DECODER,
    ONE_TOUCH_LOCKED,
    PALM_SLOT_2_UNLOCKED,
    PIN_SLOT_3_UNLOCKED,
    PRODUCT_MESSAGE,
    REMOTE_UNLOCKED,
    RF_SLOT_1_SECUREMODE,
    RF_SLOT_7_AT_PIN_SLOT_3,
    RF_SLOT_7_UNLOCKED,
    RF_SLOT_8_ERROR,
    TAMPER_DOOR_FORCED_OPEN,
    TAMPER_TYPE_0701,
    TIME,
    TITLE,
    activity_device,
    async_deliver,
    async_setup_platform,
    enable_entity,
    last_data,
    lock_operation,
    remote_operation,
)

# A time after the own times of CODE_OPERATION_SLOT_FFEE and ONE_TOUCH_LOCKED, both
# in 2056, so that the two records are inside the window.
AFTER_SLOT_FFEE = "2057-01-01T00:00:00+00:00"
# A time after every other captured and constructed reply.
NOW = datetime(2026, 11, 8, 12, tzinfo=UTC)

# The attributes of CODE_OPERATION_SLOT_1 without the event type and the name.
CODE_OPERATION_SLOT_1_ATTRIBUTES = {
    "backlog": False,
    "timestamp": "2026-10-27T05:00:44+00:00",
    "log_type": 7,
    "current_lock_state": "unlocked",
    "current_door_state": "closed",
    "slot": 1,
    "error": 0,
    "battery_level": 5899,
    "battery_level_percent": 71,
}
# The attributes of CODE_OPERATION_SLOT_FFEE without the event type and the name.
CODE_OPERATION_SLOT_FFEE_ATTRIBUTES = {
    "backlog": False,
    "timestamp": "2056-11-26T10:17:13+00:00",
    "log_type": 7,
    "current_lock_state": "unlocked",
    "current_door_state": "opened",
    "slot": 0xFFEE,
    "error": 0,
    "battery_level": 5348,
    "battery_level_percent": 73,
}
# The attributes shared by the CredentialOperation replies constructed from a
# captured one.
CREDENTIAL_OPERATION_ATTRIBUTES = {
    "backlog": False,
    "timestamp": "2026-10-30T01:50:43+00:00",
    "log_type": 14,
    "credential_error": None,
    "current_lock_state": "unlocked",
    "current_door_state": "closed",
    "battery_level": 5874,
    "battery_level_percent": 55,
}
BATTERY_INFO_DATA: dict[str, Any] = {
    ATTR_EVENT_TYPE: "battery_info",
    "timestamp": TIME,
    "log_type": 0x15,
    "battery_level_millivolt": 5880,
    "temperature": -5,
    "state_of_charge": 90,
    "state_of_health": 100,
    "battery_index": 1,
    "error": 0,
    "name": None,
}
LOCAL_EVENT_NOTIFICATION_DATA: dict[str, Any] = {
    ATTR_EVENT_TYPE: "local_event_notification",
    "timestamp": TIME,
    "log_type": 0x16,
    "notification": 7,
    "name": None,
}
PRODUCT_MESSAGE_DATA: dict[str, Any] = {
    ATTR_EVENT_TYPE: "product_message",
    "timestamp": TIME,
    "log_type": 0x17,
    "msg_type": 0x1234,
    "data": [1, 2, 3, 4, 5],
    "name": None,
}
MATTER_MESSAGE_DATA: dict[str, Any] = {
    ATTR_EVENT_TYPE: "matter_message",
    "timestamp": TIME,
    "log_type": 0x18,
    "msg_type": 0x1234,
    "data": [1, 2, 3, 4, 5],
    "name": None,
}

# The OpCode members whose source is keypad_button, remote, manual, or auto_lock.
# ONE_REPLY_PER_SOURCE holds one reply for each of those four sources, and one for
# each member outside this set.
SOURCE_OP_CODES = {
    OpCode.DOOR_STATE_CHANGED,
    OpCode.DOOR_MANUAL_STATE_CHANGE,
    OpCode.AUTO_RELOCK,
    OpCode.ONE_TOUCH,
    OpCode.INSIDE_BUTTON,
}

# One reply for each event type, in the order the types are listed.
ONE_REPLY_PER_TYPE = [
    AUTO_RELOCK_LOCKED,
    REMOTE_UNLOCKED,
    AUTO_RELOCK_SECUREMODE,
    remote_operation(LockStatus.UNLATCHED.value),
    remote_operation(LockStatus.JAMMED.value),
    remote_operation(LockStatus.UNKNOWN.value),
    RF_SLOT_8_ERROR,
    DOOR_OPENED,
    DOOR_CLOSED,
    DOOR_AJAR,
    DOOR_UNKNOWN,
    CODE_ADDED_SLOT_5,
    CODE_DELETED_SLOT_5,
    CODE_ADDED_V2_SLOT_4,
    CODE_DELETED_V2_SLOT_260,
    CREDENTIAL_ADDED_RF_SLOT_7,
    CREDENTIAL_DELETED_RF_SLOT_7,
    KEYPAD_OPEN,
    KEYPAD_WRONG_CODE,
    KEYPAD_CLOSE,
    KEYPAD_INFO,
    ALL_CODES_DELETED,
    FACTORY_RESET,
    TAMPER_DOOR_FORCED_OPEN,
    BCM_TEST,
    DPS_INFO,
    BATTERY_INFO,
    LOCAL_EVENT_NOTIFICATION,
    PRODUCT_MESSAGE,
    MATTER_MESSAGE,
    DIALOG_REBOOT,
    NO_DECODER,
]

ONE_REPLY_PER_SOURCE = [
    CODE_OPERATION_SLOT_FFEE,
    CODE_OPERATION_SLOT_1,
    RF_SLOT_7_UNLOCKED,
    FINGER_SLOT_2_UNLOCKED,
    FACE_SLOT_2_UNLOCKED,
    PALM_SLOT_2_UNLOCKED,
    ALIRO_SLOT_2_UNLOCKED,
    CREDENTIAL_TYPE_3_SLOT_2_UNLOCKED,
    KEYPAD_BUTTON_LOCKED,
    REMOTE_UNLOCKED,
    INSIDE_BUTTON_LOCKED,
    AUTO_RELOCK_LOCKED,
    *[
        lock_operation(op_code.value)
        for op_code in OpCode
        if op_code not in SOURCE_OP_CODES
    ],
    lock_operation(0x16),
    HOMEKEY_OPERATION,
]


def _activities(replies: list[bytes]) -> list[Activity]:
    """Return the activity of each reply under the unity row and the brand yale."""
    unity = next(model for model in LOCK_MODELS if model.key == "unity")
    # The replies' own times are out of order, so they are read without the
    # reader's window.
    return [
        activity_for(parse_log_event_packet(raw, Brand.YALE), unity) for raw in replies
    ]


async def test_a_code_record_fires_its_lock_state_from_source_pin_with_its_decoded_fields(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A CodeOperation fires one log record event of its lock state with source pin, its lock time, its decoded fields, the first serial, the integration's device, and name None with no platform collected."""
    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    (event,) = log_records
    assert event.data == {
        ATTR_EVENT_TYPE: "unlocked",
        "source": "pin",
        **CODE_OPERATION_SLOT_1_ATTRIBUTES,
        "name": None,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


async def test_the_entity_is_disabled_on_a_device_linked_to_cores(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    owner_entry: MockConfigEntry,
    config_entry: MockConfigEntry,
) -> None:
    """A new entry's entity is disabled by the integration, on the integration's device, created at setup with the PushLock's address and the entry's title."""
    lock = owner_entry.runtime_data.lock
    # A lower-case lock.address fails the test if the device connection takes
    # the entry's address, which core's device connection does not use.
    lock.address = ADDRESS.lower()
    core_device = device_registry.async_get_or_create(
        config_entry_id=owner_entry.entry_id,
        connections={(dr.CONNECTION_BLUETOOTH, lock.address)},
        identifiers={("yalexs_ble", "serial")},
    )

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    entity = entity_registry.async_get(ENTITY_ID)
    assert entity.unique_id == f"{ADDRESS}_activity"
    assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(ENTITY_ID) is None
    device = activity_device(hass, config_entry)
    assert entity.device_id == device.id
    assert device.connections == {(dr.CONNECTION_BLUETOOTH, lock.address)}
    assert device.name == TITLE
    config_device_registry.async_setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "config/device_registry/list_linked_devices",
            "device_id": core_device.id,
        }
    )
    msg = await client.receive_json()
    assert msg["result"]["linked_devices"] == [device.id]


async def test_a_platform_loaded_before_setup_names_the_record(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    config_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A platform of an integration loaded before setup names the record it is asked about."""
    namer = Mock(return_value="Michael")
    await async_setup_platform(hass, "keypad", async_record_name=namer)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    assert last_data(log_records)["name"] == "Michael"
    namer.assert_called_once_with(
        hass, ADDRESS, parse_log_event_packet(CODE_OPERATION_SLOT_1, Brand.YALE)
    )


@pytest.mark.usefixtures("loaded_entry")
async def test_a_platform_loaded_after_setup_names_the_record(
    hass: HomeAssistant, owner_entry: MockConfigEntry, log_records: list[Event]
) -> None:
    """A platform of an integration loaded after setup is collected and names the record."""
    namer = Mock(return_value="Michael")
    await async_setup_platform(hass, "keypad", async_record_name=namer)

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    assert last_data(log_records)["name"] == "Michael"
    namer.assert_called_once_with(
        hass, ADDRESS, parse_log_event_packet(CODE_OPERATION_SLOT_1, Brand.YALE)
    )


@pytest.mark.usefixtures("loaded_entry")
async def test_every_platform_is_asked_in_order_and_the_first_name_not_none_is_the_name(
    hass: HomeAssistant, owner_entry: MockConfigEntry, log_records: list[Event]
) -> None:
    """Every platform is asked in the order collected, and the first name that is not None is the event's name."""
    first = Mock(return_value=None)
    second = Mock(return_value="Guest")
    await async_setup_platform(hass, "first", async_record_name=first)
    await async_setup_platform(hass, "second", async_record_name=second)

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    assert last_data(log_records)["name"] == "Guest"

    first.return_value = "Michael"
    second.reset_mock()
    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    assert last_data(log_records)["name"] == "Michael"
    second.assert_called_once_with(
        hass, ADDRESS, parse_log_event_packet(CODE_OPERATION_SLOT_1, Brand.YALE)
    )


@pytest.mark.usefixtures("loaded_entry")
async def test_a_platform_that_raises_is_logged_and_passed_over(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    owner_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A platform that raises is logged with its module, and the next platform names the record."""
    raising = Mock(side_effect=RuntimeError("broken"))
    second = Mock(return_value="Guest")
    await async_setup_platform(hass, "raising", async_record_name=raising)
    await async_setup_platform(hass, "second", async_record_name=second)

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    assert last_data(log_records)["name"] == "Guest"
    (record,) = [
        record
        for record in caplog.records
        if record.name.startswith(f"custom_components.{DOMAIN}")
    ]
    assert record.levelno == logging.ERROR
    assert "async_record_name" in record.getMessage()
    assert f"custom_components.raising.{DOMAIN}" in record.getMessage()
    assert record.exc_info[0] is RuntimeError
    second.assert_called_once_with(
        hass, ADDRESS, parse_log_event_packet(CODE_OPERATION_SLOT_1, Brand.YALE)
    )


async def test_a_platform_without_the_function_warns_and_is_not_collected(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A platform module without async_record_name is logged at warning, and the event fires with name None."""
    await async_setup_platform(hass, "broken")

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    (record,) = [
        record
        for record in caplog.records
        if record.name.startswith(f"custom_components.{DOMAIN}")
    ]
    assert record.levelno == logging.WARNING
    assert "broken" in record.getMessage()
    assert "async_record_name" in record.getMessage()
    assert last_data(log_records) == {
        ATTR_EVENT_TYPE: "unlocked",
        "source": "pin",
        **CODE_OPERATION_SLOT_1_ATTRIBUTES,
        "name": None,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


@pytest.mark.parametrize(
    ("lock_model", "expected"),
    [
        pytest.param(
            "unity",
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "master_code",
                **CODE_OPERATION_SLOT_FFEE_ATTRIBUTES,
                "name": None,
            },
            id="unity_master_code",
        ),
        pytest.param(
            "doorman_classic",
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "pin",
                **CODE_OPERATION_SLOT_FFEE_ATTRIBUTES,
                "name": None,
            },
            id="doorman_classic_no_master_code_slot",
        ),
        pytest.param(
            "retired_model",
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "pin",
                **CODE_OPERATION_SLOT_FFEE_ATTRIBUTES,
                "name": None,
            },
            id="unknown_key_takes_the_other_row",
        ),
    ],
)
async def test_the_master_code_slot_comes_from_the_model_row(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
    expected: dict[str, Any],
) -> None:
    """The model row's master code slot gives the source master_code; a row without one gives pin."""
    freezer.move_to(AFTER_SLOT_FFEE)

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_FFEE)

    assert last_data(log_records) == {
        **expected,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(
            RF_SLOT_7_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "rf",
                "backlog": False,
                "timestamp": "2026-10-25T07:18:41+00:00",
                "log_type": 14,
                "credential_type": "rf",
                "slot": 7,
                "credential_error": None,
                "current_lock_state": "unlocked",
                "current_door_state": "closed",
                "battery_level": 5919,
                "battery_level_percent": 66,
                "name": None,
            },
            id="rf",
        ),
        pytest.param(
            PIN_SLOT_3_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "pin",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "pin",
                "slot": 3,
                "name": None,
            },
            id="pin",
        ),
        pytest.param(
            INSIDE_DOOR_PIN_SLOT_3_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "pin",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "inside_door_pin",
                "slot": 3,
                "name": None,
            },
            id="inside_door_pin",
        ),
        pytest.param(
            FINGER_SLOT_2_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "finger",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "finger",
                "slot": 2,
                "name": None,
            },
            id="finger",
        ),
        pytest.param(
            FACE_SLOT_2_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "face",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "face",
                "slot": 2,
                "name": None,
            },
            id="face",
        ),
        pytest.param(
            PALM_SLOT_2_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "palm",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "palm",
                "slot": 2,
                "name": None,
            },
            id="palm",
        ),
        pytest.param(
            ALIRO_SLOT_2_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "aliro",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "aliro",
                "slot": 2,
                "name": None,
            },
            id="aliro",
        ),
        pytest.param(
            CREDENTIAL_TYPE_3_SLOT_2_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "credential",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "unknown_03",
                "slot": 2,
                "name": None,
            },
            id="type_outside_lockcred",
        ),
        pytest.param(
            RF_SLOT_8_ERROR,
            {
                ATTR_EVENT_TYPE: "credential_error",
                **CREDENTIAL_OPERATION_ATTRIBUTES,
                "credential_type": "rf",
                "slot": 8,
                "credential_error": 0xF3,
                "current_lock_state": None,
                "current_door_state": None,
                "name": None,
            },
            id="credential_error",
        ),
    ],
)
async def test_a_credential_operation_fires_its_lock_state_with_the_source_of_its_credential(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
    raw: bytes,
    expected: dict[str, Any],
) -> None:
    """A CredentialOperation fires its lock state with its credential's source, and a refused one fires credential_error with no source."""
    await async_deliver(owner_entry, raw)

    assert last_data(log_records) == {
        **expected,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(
            KEYPAD_BUTTON_LOCKED,
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "keypad_button",
                "op_code": "door_state_changed",
                "key_slot": 0xFF,
            },
            id="keypad_button_key_slot_ff",
        ),
        pytest.param(
            ONE_TOUCH_LOCKED,
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "keypad_button",
                "op_code": "one_touch",
            },
            id="keypad_button_one_touch",
        ),
        pytest.param(
            REMOTE_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "remote",
                "op_code": "door_state_changed",
                "key_slot": 0,
                "current_lock_state": "unlocked",
            },
            id="remote",
        ),
        pytest.param(
            INSIDE_BUTTON_LOCKED,
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "manual",
                "op_code": "inside_button",
            },
            id="manual_inside_button",
        ),
        pytest.param(
            MANUAL_UNLOCKED,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "manual",
                "op_code": "door_manual_state_change",
            },
            id="manual_door_manual_state_change",
        ),
        pytest.param(
            AUTO_RELOCK_LOCKED,
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "auto_lock",
                "current_lock_state": "locked",
            },
            id="auto_lock",
        ),
        pytest.param(
            AUTO_RELOCK_SECUREMODE,
            {
                ATTR_EVENT_TYPE: "secured",
                "source": "auto_lock",
                "current_lock_state": "securemode",
            },
            id="auto_lock_securemode",
        ),
        pytest.param(
            lock_operation(OpCode.LOW_BAT_AUTO_UNLOCK.value),
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "low_bat_auto_unlock",
                "op_code": "low_bat_auto_unlock",
            },
            id="op_code_member",
        ),
        pytest.param(
            lock_operation(OpCode.ALIRO.value),
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "aliro_operation",
                "op_code": "aliro",
            },
            id="op_code_aliro",
        ),
        pytest.param(
            lock_operation(0x16),
            {
                ATTR_EVENT_TYPE: "locked",
                "source": "lock_operation",
                "op_code": "unknown_16",
            },
            id="op_code_outside_opcode",
        ),
        pytest.param(
            DOOR_OPENED,
            {ATTR_EVENT_TYPE: "door_opened", "current_door_state": "opened"},
            id="door_opened",
        ),
        pytest.param(
            DOOR_CLOSED,
            {ATTR_EVENT_TYPE: "door_closed", "current_door_state": "closed"},
            id="door_closed",
        ),
        pytest.param(
            DOOR_AJAR,
            {ATTR_EVENT_TYPE: "door_ajar", "current_door_state": "ajar"},
            id="door_ajar",
        ),
        pytest.param(
            DOOR_UNKNOWN,
            {ATTR_EVENT_TYPE: "door_state_changed", "current_door_state": "unknown"},
            id="door_state_changed",
        ),
    ],
)
@pytest.mark.usefixtures("loaded_entry")
async def test_an_operation_fires_its_lock_state_with_its_source_and_a_door_record_its_door_state(
    freezer: FrozenDateTimeFactory,
    owner_entry: MockConfigEntry,
    log_records: list[Event],
    raw: bytes,
    expected: dict[str, Any],
) -> None:
    """A LockOperation fires its lock state with its source, and a DoorStateChanged the door's new state with no source, each with name None."""
    # The own time of ONE_TOUCH_LOCKED is in 2056.
    freezer.move_to(AFTER_SLOT_FFEE)

    await async_deliver(owner_entry, raw)

    data = last_data(log_records)
    assert data.items() >= expected.items()
    assert ("source" in data) == ("source" in expected)
    assert data["name"] is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        *(
            pytest.param(
                remote_operation(lock_state.value),
                {
                    ATTR_EVENT_TYPE: event_type,
                    "source": "remote",
                    "current_lock_state": lock_state.name.lower(),
                    "name": None,
                },
                id=event_type,
            )
            for lock_state, event_type in (
                (LockStatus.LOCKED, "locked"),
                (LockStatus.UNLOCKED, "unlocked"),
                (LockStatus.SECUREMODE, "secured"),
                (LockStatus.UNLATCHED, "unlatched"),
                (LockStatus.JAMMED, "jammed"),
                (LockStatus.UNKNOWN, "lock_state"),
            )
        ),
        pytest.param(
            remote_operation(0x08),
            {
                ATTR_EVENT_TYPE: "lock_state",
                "source": "remote",
                "current_lock_state": "unknown_08",
                "name": None,
            },
            id="lock_state_with_no_name",
        ),
        pytest.param(
            RF_SLOT_1_SECUREMODE,
            {ATTR_EVENT_TYPE: "secured", "source": "rf", "slot": 1, "name": None},
            id="credential_use",
        ),
        pytest.param(
            HOMEKEY_OPERATION_LOCKED,
            {ATTR_EVENT_TYPE: "locked", "source": "homekey_operation", "name": None},
            id="homekey_operation",
        ),
        pytest.param(
            CREDENTIAL_ADDED_RF_SLOT_7_LOCKED,
            {
                ATTR_EVENT_TYPE: "credential_added",
                "current_lock_state": "locked",
                "name": None,
            },
            id="credential_added",
        ),
        pytest.param(
            DOOR_OPENED,
            {ATTR_EVENT_TYPE: "door_opened", "name": None},
            id="door_opened",
        ),
    ],
)
async def test_a_record_of_an_operation_or_a_use_fires_its_lock_state_with_its_source(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
    raw: bytes,
    expected: dict[str, Any],
) -> None:
    """A record of an operation or a credential's use fires its lock state's type with its source, and a credential added or a door record its kind with no source."""
    await async_deliver(owner_entry, raw)

    data = last_data(log_records)
    assert data.items() >= expected.items()
    assert ("source" in data) == ("source" in expected)


@pytest.mark.parametrize("raw", [END_OF_LOG, END_OF_LOG_DIRTY])
@pytest.mark.usefixtures("loaded_entry")
async def test_a_get_log_error_fires_no_event(
    owner_entry: MockConfigEntry, log_records: list[Event], raw: bytes
) -> None:
    """A GetLogError, with its dirty bit clear or set, fires no log record event and takes no serial."""
    await async_deliver(owner_entry, raw)

    assert log_records == []
    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)
    assert [event.data["serial"] for event in log_records] == [1]


async def test_automations_on_the_log_record_event_run_once_per_matching_record(
    hass: HomeAssistant, owner_entry: MockConfigEntry, loaded_entry: MockConfigEntry
) -> None:
    """Two records in one own second each run the automation whose event data matches their event type and source, and no other."""
    calls = async_mock_service(hass, "test", "automation")
    assert await async_setup_component(
        hass,
        AUTOMATION_DOMAIN,
        {
            AUTOMATION_DOMAIN: [
                {
                    "triggers": {
                        "trigger": "event",
                        "event_type": EVENT_LOG_RECORD,
                        "event_data": {"event_type": "unlocked", "source": source},
                    },
                    "actions": {
                        "action": "test.automation",
                        "data": {"source": source},
                    },
                }
                for source in ("pin", "rf", "remote")
            ]
        },
    )

    await async_deliver(owner_entry, PIN_SLOT_3_UNLOCKED)
    await async_deliver(owner_entry, RF_SLOT_7_AT_PIN_SLOT_3)
    await hass.async_block_till_done()

    assert [call.data["source"] for call in calls] == ["pin", "rf"]


async def test_a_disabled_entity_leaves_the_reader_firing_log_record_events(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """With the entity disabled, the entry's reader is registered and fires log record events, and the entity has no state."""
    owner_entry.runtime_data.lock.register_log_record_callback.assert_called_once_with(
        loaded_entry.runtime_data.async_log_record
    )

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    assert [event.data[ATTR_EVENT_TYPE] for event in log_records] == ["unlocked"]
    assert hass.states.get(ENTITY_ID) is None


async def test_a_fired_record_names_cores_lock_entity_and_the_entity_state_does_not(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    owner_entry: MockConfigEntry,
    config_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """The log record event names core's lock entity, found by the PushLock's address, and the integration's device, and the event entity's state has no entity_id."""
    lock = owner_entry.runtime_data.lock
    # The lower-case address differs from the entry's, so a lookup by the entry's
    # address finds no lock entity.
    lock.address = ADDRESS.lower()
    core_lock = entity_registry.async_get_or_create(
        LOCK_DOMAIN, OWNER_DOMAIN, lock.address, config_entry=owner_entry
    )
    enable_entity(entity_registry, config_entry)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    (event,) = log_records
    assert event.data["entity_id"] == core_lock.entity_id
    assert event.data["device_id"] == activity_device(hass, config_entry).id
    state = hass.states.get(ENTITY_ID)
    assert state.attributes["serial"] == 1
    assert "entity_id" not in state.attributes


async def test_an_enabled_entity_fires_each_record_under_its_log_record_event(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    owner_entry: MockConfigEntry,
    config_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """An enabled entity takes each fired record's data less the device, under the log record event's context, at the time received; a discarded record writes no state."""
    freezer.move_to(NOW)
    enable_entity(entity_registry, config_entry)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    changes = async_capture_events(hass, EVENT_STATE_CHANGED)
    namer = Mock(return_value="Guest")
    await async_setup_platform(hass, "keypad", async_record_name=namer)

    await async_deliver(owner_entry, CODE_OPERATION_SLOT_1)

    (event,) = log_records
    (change,) = changes
    expected = dict(event.data)
    del expected["device_id"]
    state = change.data["new_state"]
    assert state.entity_id == ENTITY_ID
    assert state.attributes == {
        **expected,
        ATTR_EVENT_TYPES: list(EVENT_TYPES),
        ATTR_FRIENDLY_NAME: f"{TITLE} Activity",
    }
    assert (state.attributes[ATTR_EVENT_TYPE], state.attributes["source"]) == (
        "unlocked",
        "pin",
    )
    assert state.context.id == event.context.id
    assert datetime.fromisoformat(state.state) == NOW

    # The own time of CODE_OPERATION_SLOT_FFEE is decades after NOW.
    await async_deliver(owner_entry, CODE_OPERATION_SLOT_FFEE)

    assert len(log_records) == 1
    assert len(changes) == 1


async def test_code_records_hold_their_codes_and_are_named(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A CodeAddedv2 holds its code and is named by its PIN slot, and a KeypadWrongCode holds its keycode."""
    device_id = activity_device(hass, loaded_entry).id
    namer = Mock(
        side_effect=lambda hass, address, record: (
            "Guest" if isinstance(record, CodeAddedv2) else None
        )
    )
    await async_setup_platform(hass, "keypad", async_record_name=namer)

    await async_deliver(owner_entry, CODE_ADDED_V2_SLOT_4)

    assert last_data(log_records) == {
        ATTR_EVENT_TYPE: "code_added_v2",
        "backlog": False,
        "timestamp": TIME,
        "log_type": 0x0A,
        "slot": 4,
        "code": "000000000001E240",
        "name": "Guest",
        "serial": 1,
        "device_id": device_id,
    }
    namer.assert_called_once_with(
        hass, ADDRESS, parse_log_event_packet(CODE_ADDED_V2_SLOT_4, Brand.YALE)
    )

    await async_deliver(owner_entry, KEYPAD_WRONG_CODE)

    assert last_data(log_records) == {
        ATTR_EVENT_TYPE: "keypad_wrong_code",
        "backlog": False,
        "timestamp": TIME,
        "log_type": 0x02,
        "keycode": "123456FFFFFFFFFF",
        "name": None,
        "serial": 2,
        "device_id": device_id,
    }
    namer.assert_called_with(
        hass, ADDRESS, parse_log_event_packet(KEYPAD_WRONG_CODE, Brand.YALE)
    )


async def test_a_lock_operation_holds_byte_15_as_battery_level_percent_alone(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A LockOperation's event holds byte 15 as battery_level_percent and has no error."""
    await async_deliver(owner_entry, AUTO_RELOCK_LOCKED)

    assert last_data(log_records) == {
        ATTR_EVENT_TYPE: "locked",
        "source": "auto_lock",
        "backlog": False,
        "log_type": 0x00,
        "op_code": "auto_relock",
        "current_lock_state": "locked",
        "key_slot": 0,
        "timestamp": "2026-10-25T07:19:23+00:00",
        "battery_level": 5920,
        "temperature": 25,
        "battery_level_percent": 0x3F,
        "name": None,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


def _code_added_v2_slot_4(code: str) -> dict[str, Any]:
    """Return the event data of CODE_ADDED_V2_SLOT_4 with code, less the serial and the device."""
    return {
        ATTR_EVENT_TYPE: "code_added_v2",
        "backlog": False,
        "timestamp": TIME,
        "log_type": 0x0A,
        "slot": 4,
        "code": code,
        "name": None,
    }


@pytest.mark.parametrize(
    ("runtime_data", "raw", "expected"),
    [
        pytest.param(
            {"brand": "august"},
            CODE_ADDED_V2_SLOT_4,
            _code_added_v2_slot_4("123456"),
            id="august_code_in_decimal",
        ),
        *(
            pytest.param(
                runtime_data,
                CODE_ADDED_V2_SLOT_4,
                _code_added_v2_slot_4("000000000001E240"),
                id=f"{case}_code_in_hex",
            )
            for case, runtime_data in (
                ("brand_none", {"brand": None}),
                ("no_brand", {}),
            )
        ),
        *(
            pytest.param(
                runtime_data,
                raw,
                {"backlog": False, **data},
                id=f"{case}_{raw[4]:02x}_as_yale",
            )
            for case, runtime_data in (
                ("brand_none", {"brand": None}),
                ("no_brand", {}),
            )
            for raw, data in (
                (BATTERY_INFO, BATTERY_INFO_DATA),
                (LOCAL_EVENT_NOTIFICATION, LOCAL_EVENT_NOTIFICATION_DATA),
                (PRODUCT_MESSAGE, PRODUCT_MESSAGE_DATA),
                (MATTER_MESSAGE, MATTER_MESSAGE_DATA),
            )
        ),
    ],
)
async def test_the_brand_of_cores_entry_decides_how_a_record_decodes(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    config_entry: MockConfigEntry,
    log_records: list[Event],
    runtime_data: dict[str, Any],
    raw: bytes,
    expected: dict[str, Any],
) -> None:
    """The brand august gives a CodeAddedv2 code in decimal; no brand, None or missing, decodes as Yale, the code in hex and 0x15 to 0x18 as Yale's types."""
    owner_entry.runtime_data = SimpleNamespace(
        lock=owner_entry.runtime_data.lock, **runtime_data
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    await async_deliver(owner_entry, raw)

    assert last_data(log_records) == {
        **expected,
        "serial": 1,
        "device_id": activity_device(hass, config_entry).id,
    }


@pytest.mark.usefixtures("loaded_entry")
async def test_a_brand_set_after_setup_decodes_the_next_record(
    owner_entry: MockConfigEntry, log_records: list[Event]
) -> None:
    """The brand set on the runtime data of core's entry after setup decodes the next record."""
    await async_deliver(owner_entry, CODE_ADDED_V2_SLOT_4)
    owner_entry.runtime_data.brand = "august"
    await async_deliver(owner_entry, CODE_ADDED_V2_SLOT_4)

    assert [event.data["code"] for event in log_records] == [
        "000000000001E240",
        "123456",
    ]


async def test_a_lock_deadbolt_jam_with_the_brand_august_fires_unknown_record_with_its_fields_at_its_own_time(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """With the brand august, a LockDeadboltJam fires unknown_record with its time, its decoded fields, and its bytes, at its own time."""
    owner_entry.runtime_data.brand = "august"

    await async_deliver(owner_entry, AUGUST_DEADBOLT_JAM)

    (jam,) = log_records
    assert dict(jam.data) == {
        ATTR_EVENT_TYPE: "unknown_record",
        "backlog": False,
        "log_type": 0x16,
        "timestamp": TIME,
        "battery_level": 6000,
        "jam_state": "occurs_during_unlocking",
        "raw": AUGUST_DEADBOLT_JAM.hex(),
        "name": None,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }
    assert jam.time_fired.isoformat() == TIME


async def test_a_matter_event_with_the_brand_august_fires_unknown_record_with_its_event_type_as_record_event_type(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """With the brand august, a MatterEvent fires unknown_record with its event type as record_event_type beside its other decoded fields, at its own time."""
    owner_entry.runtime_data.brand = "august"

    await async_deliver(owner_entry, AUGUST_MATTER_EVENT)

    (matter,) = log_records
    assert dict(matter.data) == {
        ATTR_EVENT_TYPE: "unknown_record",
        "backlog": False,
        "log_type": 0x18,
        "timestamp": TIME,
        "record_event_type": "fabric_added",
        "fabric_index": 2,
        "fabric_vendor_id": 0xFFF1,
        "registration_status": None,
        "raw": AUGUST_MATTER_EVENT.hex(),
        "name": None,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }
    assert matter.time_fired.isoformat() == TIME


async def test_a_combination_of_credential_type_flags_is_published_as_its_number(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """With the brand august, a LockOperationBlame whose credential types are PIN and RF_ID publishes them as their number."""
    owner_entry.runtime_data.brand = "august"

    await async_deliver(owner_entry, AUGUST_LOCK_OPERATION_BLAME_PIN_RF_ID)

    assert last_data(log_records)["op_lock_cred_types"] == 6


@pytest.mark.parametrize("raw", ONE_REPLY_PER_TYPE)
@pytest.mark.usefixtures("loaded_entry")
async def test_every_event_holds_the_record_type_after_backlog(
    freezer: FrozenDateTimeFactory,
    owner_entry: MockConfigEntry,
    log_records: list[Event],
    raw: bytes,
) -> None:
    """The event of each type holds log_type, the record's type at byte 4, as the attribute after backlog."""
    freezer.move_to(AFTER_SLOT_FFEE)

    await async_deliver(owner_entry, raw)

    assert list(last_data(log_records).items())[:2] == [
        ("backlog", False),
        ("log_type", raw[4]),
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param(
            KEYPAD_OPEN,
            {
                ATTR_EVENT_TYPE: "keypad_open",
                "timestamp": TIME,
                "log_type": 0x01,
                "keycode": "123456FFFFFFFFFF",
                "name": None,
            },
            id="keypad_open",
        ),
        pytest.param(
            KEYPAD_CLOSE,
            {
                ATTR_EVENT_TYPE: "keypad_close",
                "timestamp": TIME,
                "log_type": 0x08,
                "keycode": "123456FFFFFFFFFF",
                "name": None,
            },
            id="keypad_close",
        ),
        pytest.param(
            CODE_ADDED_SLOT_5,
            {
                ATTR_EVENT_TYPE: "code_added",
                "timestamp": TIME,
                "log_type": 0x03,
                "slot": 5,
                "code": "123456FFFFFFFFFF",
                "name": None,
            },
            id="code_added",
        ),
        pytest.param(
            CODE_DELETED_SLOT_5,
            {
                ATTR_EVENT_TYPE: "code_deleted",
                "timestamp": TIME,
                "log_type": 0x05,
                "slot": 5,
                "name": None,
            },
            id="code_deleted",
        ),
        pytest.param(
            ALL_CODES_DELETED,
            {
                ATTR_EVENT_TYPE: "all_codes_deleted",
                "timestamp": TIME,
                "log_type": 0x06,
                "name": None,
            },
            id="all_codes_deleted",
        ),
        pytest.param(
            FACTORY_RESET,
            {
                ATTR_EVENT_TYPE: "factory_reset",
                "timestamp": TIME,
                "log_type": 0x09,
                "reset_source": 0,
                "name": None,
            },
            id="factory_reset",
        ),
        pytest.param(
            CODE_DELETED_V2_SLOT_260,
            {
                ATTR_EVENT_TYPE: "code_deleted_v2",
                "timestamp": TIME,
                "log_type": 0x0B,
                "slot": 260,
                "name": None,
            },
            id="code_deleted_v2",
        ),
        pytest.param(
            CREDENTIAL_ADDED_RF_SLOT_7,
            {
                ATTR_EVENT_TYPE: "credential_added",
                "timestamp": TIME,
                "log_type": 0x0C,
                "credential_type": "rf",
                "slot": 7,
                "credential_error": None,
                "current_lock_state": "unlocked",
                "current_door_state": "closed",
                "battery_level": 5919,
                "battery_level_percent": 66,
                "name": None,
            },
            id="credential_added",
        ),
        pytest.param(
            CREDENTIAL_DELETED_RF_SLOT_7,
            {
                ATTR_EVENT_TYPE: "credential_deleted",
                "timestamp": TIME,
                "log_type": 0x0D,
                "credential_type": "rf",
                "slot": 7,
                "credential_error": None,
                "current_lock_state": "unlocked",
                "current_door_state": "closed",
                "battery_level": 5919,
                "battery_level_percent": 66,
                "name": None,
            },
            id="credential_deleted",
        ),
        *(
            pytest.param(
                raw,
                {
                    ATTR_EVENT_TYPE: event_type,
                    "timestamp": TIME,
                    "log_type": raw[4],
                    "credential_type": "unknown_03",
                    "slot": 7,
                    "credential_error": None,
                    "current_lock_state": "unlocked",
                    "current_door_state": "closed",
                    "battery_level": 5919,
                    "battery_level_percent": 66,
                    "name": None,
                },
                id=f"{event_type}_type_outside_lockcred",
            )
            for raw, event_type in (
                (CREDENTIAL_ADDED_TYPE_3_SLOT_7, "credential_added"),
                (CREDENTIAL_DELETED_TYPE_3_SLOT_7, "credential_deleted"),
            )
        ),
        pytest.param(
            TAMPER_DOOR_FORCED_OPEN,
            {
                ATTR_EVENT_TYPE: "tamper",
                "timestamp": TIME,
                "log_type": 0x0F,
                "tamper_type": "door_forced_open",
                "name": None,
            },
            id="tamper",
        ),
        pytest.param(
            TAMPER_TYPE_0701,
            {
                ATTR_EVENT_TYPE: "tamper",
                "timestamp": TIME,
                "log_type": 0x0F,
                "tamper_type": "unknown_701",
                "name": None,
            },
            id="tamper_type_outside_tampertype",
        ),
        pytest.param(
            BCM_TEST,
            {
                ATTR_EVENT_TYPE: "bcm_test",
                "timestamp": TIME,
                "log_type": 0x10,
                "error": 1,
                "seconds": 60,
                "adv_counter": 10000,
                "name": None,
            },
            id="bcm_test",
        ),
        pytest.param(
            HOMEKEY_OPERATION,
            {
                ATTR_EVENT_TYPE: "unlocked",
                "source": "homekey_operation",
                "timestamp": TIME,
                "log_type": 0x12,
                "current_lock_state": "unlocked",
                "battery_level_decivolt": 58,
                "key_id": 0xDEADBEEF,
                "error": 0,
                "door_lock_state_high_nibble": 0,
                "name": None,
            },
            id="homekey_operation",
        ),
        pytest.param(
            DPS_INFO,
            {
                ATTR_EVENT_TYPE: "dps_info",
                "timestamp": TIME,
                "log_type": 0x13,
                "battery_level_percent": 80,
                "name": None,
            },
            id="dps_info",
        ),
        pytest.param(
            BATTERY_INFO,
            BATTERY_INFO_DATA,
            id="battery_info",
        ),
        pytest.param(
            LOCAL_EVENT_NOTIFICATION,
            LOCAL_EVENT_NOTIFICATION_DATA,
            id="local_event_notification",
        ),
        pytest.param(
            PRODUCT_MESSAGE,
            PRODUCT_MESSAGE_DATA,
            id="product_message",
        ),
        pytest.param(
            MATTER_MESSAGE,
            MATTER_MESSAGE_DATA,
            id="matter_message",
        ),
        pytest.param(
            DIALOG_REBOOT,
            {
                ATTR_EVENT_TYPE: "dialog_reboot",
                "timestamp": TIME,
                "log_type": 0x40,
                "lock_state": "locked",
                "door_state": "closed",
                "num_ble_conn": 2,
                "reboot_reason": 3,
                "task_id": 7,
                "pc": 0x12345678,
                "name": None,
            },
            id="dialog_reboot",
        ),
        pytest.param(
            NO_DECODER,
            {
                ATTR_EVENT_TYPE: "unknown_record",
                "log_type": 0x1A,
                "raw": NO_DECODER.hex(),
                "name": None,
            },
            id="unknown_record",
        ),
    ],
)
async def test_each_other_record_class_fires_its_type_with_its_decoded_fields(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
    raw: bytes,
    expected: dict[str, Any],
) -> None:
    """Every other record class fires its kind, or a HomekeyOperation its lock state with its source, with each decoded field, and an undecoded record its raw bytes."""
    await async_deliver(owner_entry, raw)

    assert last_data(log_records) == {
        "backlog": False,
        **expected,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


class _LaterCodeAdded(CodeAdded):
    """Stand in for a subclass of CodeAdded that a later version of the library adds."""


class _LaterCredentialAdded(CredentialAdded):
    """Stand in for a subclass of CredentialAdded that a later version of the library adds."""


class _LaterKeypadInfo(KeypadInfo):
    """Stand in for a subclass of KeypadInfo that a later version of the library adds."""


@pytest.mark.parametrize(
    ("record_class", "raw", "event_type"),
    [
        pytest.param(_LaterCodeAdded, CODE_ADDED_SLOT_5, "code_added", id="code"),
        pytest.param(
            _LaterCredentialAdded,
            CREDENTIAL_ADDED_RF_SLOT_7,
            "credential_added",
            id="credential",
        ),
        pytest.param(_LaterKeypadInfo, KEYPAD_INFO, "keypad_info", id="other"),
    ],
)
@pytest.mark.usefixtures("loaded_entry")
async def test_a_subclass_of_a_record_class_fires_the_type_of_its_class(
    owner_entry: MockConfigEntry,
    log_records: list[Event],
    record_class: type[LogRecord],
    raw: bytes,
    event_type: str,
) -> None:
    """A record of a subclass the library adds fires the type of the record class it derives from."""
    with patch(
        "custom_components.yalexs_ble_activity.reader.parse_log_event_packet",
        side_effect=lambda raw, brand: record_class.decode(raw),
    ):
        await async_deliver(owner_entry, raw)

    assert last_data(log_records)[ATTR_EVENT_TYPE] == event_type


@dataclass(frozen=True)
class _LaterRecord(LogRecord):
    """Stand in for a record class that a later version of the library adds and that has no event type here."""

    value: int

    @classmethod
    def decode(cls, raw: bytes) -> Self:
        """Build the record with byte 5 as its value."""
        return cls(raw, value=raw[5])


async def test_a_record_class_with_no_type_fires_unknown_record_with_its_bytes(
    hass: HomeAssistant,
    owner_entry: MockConfigEntry,
    loaded_entry: MockConfigEntry,
    log_records: list[Event],
) -> None:
    """A record of a class with no event type fires unknown_record with its decoded fields and its raw bytes."""
    with patch(
        "custom_components.yalexs_ble_activity.reader.parse_log_event_packet",
        side_effect=lambda raw, brand: _LaterRecord.decode(raw),
    ):
        await async_deliver(owner_entry, NO_DECODER)

    assert last_data(log_records) == {
        ATTR_EVENT_TYPE: "unknown_record",
        "backlog": False,
        "log_type": 0x1A,
        "value": 0x78,
        "raw": NO_DECODER.hex(),
        "name": None,
        "serial": 1,
        "device_id": activity_device(hass, loaded_entry).id,
    }


def test_event_types_list_each_type_once_in_the_table_order_and_no_source() -> None:
    """EVENT_TYPES holds each type once, in the order of the types of one record of each type, and none of the sources."""
    types = [activity.event_type for activity in _activities(ONE_REPLY_PER_TYPE)]
    sources = [activity.source for activity in _activities(ONE_REPLY_PER_SOURCE)]

    assert types == list(EVENT_TYPES)
    assert len(set(EVENT_TYPES)) == len(EVENT_TYPES)
    assert None not in sources
    assert len(set(sources)) == len(sources)
    assert set(EVENT_TYPES).isdisjoint(sources)


def test_translations_and_words_name_each_event_type_source_and_lock_state() -> None:
    """The translations hold a state name for each event type and each source and for no other, each type's and source's logbook words equal its state name, less any " (v2)" suffix, but for the first letter's case, and each LockStatus member has logbook words under its name in lower case."""
    translations = json.loads(
        (
            Path(__file__).parents[1]
            / "custom_components"
            / DOMAIN
            / "translations"
            / "en.json"
        ).read_text()
    )

    activity = translations["entity"]["event"]["activity"]
    assert activity["name"] == "Activity"
    type_names = activity["state_attributes"]["event_type"]["state"]
    source_names = activity["state_attributes"]["source"]["state"]
    assert type_names.keys() == set(EVENT_TYPES)
    assert source_names.keys() == {
        reply_activity.source for reply_activity in _activities(ONE_REPLY_PER_SOURCE)
    }
    assert type_names.keys().isdisjoint(source_names)
    names = type_names | source_names
    assert EVENT_TYPE_WORDS.keys() == names.keys()
    assert {
        key: word[0].upper() + word[1:] for key, word in EVENT_TYPE_WORDS.items()
    } == {key: name.removesuffix(" (v2)") for key, name in names.items()}
    assert LOCK_STATE_WORDS.keys() == {status.name.lower() for status in LockStatus}
