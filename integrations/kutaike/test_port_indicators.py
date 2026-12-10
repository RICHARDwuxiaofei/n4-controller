"""Offline regression for switching indicators; no loopback service or Bluetooth."""
import asyncio
import io
import unittest
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, patch

from PIL import Image
import live_readonly as live
import monitor as m
import n4_charger as n4
from cuktech_ultra.spec import (
    PropertyReadReq, SpecOpcode, SpecValueType, encode_get_properties, encode_set_properties,
)
from cuktech_ultra.device import build_enter_app_write


def switch_reply(value, **fields):
    prop = dict(siid=2, piid=16, code=0, value_type=SpecValueType.UINT8, value=value)
    prop.update(fields)
    return Row(tid=7, version=2, opcode=SpecOpcode.GET_PROPERTIES_RSP, properties=[Row(**prop)])


class EnableTests(unittest.TestCase):
    def test_exact_optional_read_only(self):
        m.validate_read_frame(encode_get_properties(7, [m.PORT_ENABLE_READ], version=2), 7)
        with self.assertRaises(PermissionError):
            m.validate_read_frame(encode_get_properties(7, [m.PORT_ENABLE_READ, PropertyReadReq(2, 1)], version=2), 7)
        with self.assertRaises(PermissionError):
            m.validate_read_frame(encode_set_properties(7, [build_enter_app_write()], version=2), 7)

    def test_mask_is_solicited_and_well_typed(self):
        for value in range(16):
            self.assertEqual(live.decode_enable_mask(switch_reply(value), 7), value)
        for reply in [switch_reply(16), switch_reply(-1), switch_reply(True),
                      switch_reply(15, code=1), switch_reply(15, value_type=SpecValueType.UINT32),
                      switch_reply(15, piid=18), switch_reply(15, siid=1)]:
            self.assertIsNone(live.decode_enable_mask(reply, 7))
        self.assertIsNone(live.decode_enable_mask(switch_reply(15), 8))

    def test_enable_is_independent_of_load_and_shared_metering(self):
        values = [(1, 0), (2, 0), (3, 0x11), (4, 0)]
        read = AsyncMock(return_value=[Row(siid=2, piid=p, code=0, value=v) for p, v in values])
        client = Row(get_properties=read, _read_enable_mask=AsyncMock(return_value=7))
        ports = asyncio.run(live.Client.sample(client))
        self.assertFalse(ports["c1"]["active"])
        self.assertTrue(ports["c1"]["enabled"])
        self.assertEqual(ports["a"]["combined_into"], "c3")
        self.assertFalse(ports["a"]["enabled"])
        client._read_enable_mask.return_value = None
        self.assertTrue(all(p["enabled"] is None for p in asyncio.run(live.Client.sample(client)).values()))

    def test_no_switch_state_fallback_on_timeout(self):
        send = AsyncMock(side_effect=TimeoutError)
        client = Row(_spec_version=2, _next_tid=lambda: 7, _send_spec_request=send)
        self.assertIsNone(asyncio.run(live.Client._read_enable_mask(client)))
        send.assert_awaited_once_with(encode_get_properties(7, [m.PORT_ENABLE_READ], version=2), 7)

    def test_enabled_at_zero_watts_is_visibly_brighter_than_disabled(self):
        try:
            from src import renderer
        except ImportError:
            root = Path(__file__).resolve().parent
            _, renderer = n4.load_n4(root.parent / "N4")
        measurements = dict(power_w=0.0, voltage_v=0.0, current_a=0.0, active=False)
        ports = dict(c1={**measurements, "enabled": True}, c2={**measurements, "enabled": False},
                     c3={**measurements, "enabled": None})
        banner = n4.long_strip({"ports": ports}, renderer)
        with Image.open(io.BytesIO(banner)) as flipped:
            img = flipped.convert("L").rotate(180)
        self.assertEqual(img.size, (800, 112))
        self.assertGreater(img.getpixel((160, 56)), img.getpixel((360, 56)) + 18)
        self.assertGreater(img.crop((12, 41, 170, 78)).getextrema()[1],
                           img.crop((212, 41, 370, 78)).getextrema()[1] + 90)


if __name__ == "__main__":
    unittest.main()
