"""Opt-in C3/A re-enable tests: fake wire, fake N4, no hardware or credentials."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import live_port_off as p
import n4_charger as gui


def fields(mask, *, c3=0, a=0):
    return {16: mask, 3: c3, 4: a}


class Fake:
    is_connected = True
    uncertain = False

    def __init__(self, samples, *, allow_enable=True):
        self.samples = iter(samples)
        self.writes = []
        self.allow_enable = allow_enable

    async def mask_fields(self):
        return next(self.samples)

    async def commit_once(self, port, row, deadline, *, enable=False):
        before = row[16]
        after = (before | p.BITS[port]) if enable else (before & ~p.BITS[port])
        self.writes.append((port, before, after, enable))
        return after


def activate(device, port):
    return asyncio.run(p.perform(device, port, time.monotonic() + 3, lambda: True, enable=True))


class Toggle(unittest.TestCase):
    def test_enable_each_port_from_all_four_shared_port_masks(self):
        for port, bit in p.BITS.items():
            for before in range(16):
                after = before | bit
                d = Fake([fields(before), fields(before), fields(after)])
                expected = "unavailable" if before & 3 != 3 else "already_on" if before & bit else "on"
                with self.subTest(port=port, before=before):
                    self.assertEqual(activate(d, port), expected)
                    self.assertEqual(d.writes, [(port, before, after, True)] if expected == "on" else [])

    def test_enable_fail_closed(self):
        for port, samples, allowed in [
            ("c1", [], True), ("c2", [], True), ("a", [], False),
            ("c3", [fields(3, a=0x11)], True), ("a", [fields(3, c3=0x11000001)], True),
            ("a", [fields(3), fields(7)], True), ("c3", [fields(3, c3=0x11000001)], True),
        ]:
            with self.subTest(port=port, samples=samples, allowed=allowed):
                d = Fake(samples, allow_enable=allowed)
                self.assertIn(activate(d, port), ("unavailable", "shared"))
                self.assertEqual(d.writes, [])

    def test_confirmation_without_expected_mask_is_not_success(self):
        d = Fake([fields(3), fields(3), fields(3)])
        self.assertEqual(activate(d, "c3"), "failed")
        self.assertTrue(d.uncertain)
        self.assertEqual(d.writes, [("c3", 3, 7, True)])

    def test_exact_capability_gated_enable_frame(self):
        class Client(p.Capped):
            cap_ready = True
            _spec_version = 2
            @property
            def is_connected(self):
                return True
        d = Client.__new__(Client)
        d._spec_lock = asyncio.Lock()
        d._next_tid = lambda: 7
        reply = N(tid=7, version=2, opcode=p.Op.SET_PROPERTIES_RSP, properties=[N(siid=2, piid=16, code=0)])
        with patch.object(p.CuktechUltraClient, "_send_spec_request", new=AsyncMock(return_value=reply)) as send:
            for port, after in (("c3", 7), ("a", 11)):
                d.allow_enable = False
                with self.assertRaises(PermissionError):
                    asyncio.run(d.commit_once(port, fields(3), time.monotonic()+3, enable=True))
                send.assert_not_awaited()
                d.allow_enable = True
                self.assertEqual(asyncio.run(d.commit_once(port, fields(3), time.monotonic()+3, enable=True)), after)
                send.assert_awaited_once_with(d, p.encode_set_properties(7, [p.Write(2, 16, p.Ty.UINT8, after)], version=2), 7)
                send.reset_mock()

    def test_ui_uses_verified_switch_not_power_and_old_mode_rejects_enable(self):
        with tempfile.TemporaryDirectory() as td:
            inbox = Path(td)/"private"/"port-off"
            inbox.mkdir(parents=True)
            old = p.Box(inbox)
            old.begin()
            old.touch()
            ports = {key: {"enabled": False, "active": False, "power_w": 0} for key in gui.PORTS}
            state = dict(source="live", status="ready", updated_at=time.time(), ports=ports)
            self.assertEqual(gui.enqueue_port_off("c3", state, inbox=inbox, toggle=True), (None, "未解锁"))
            self.assertFalse(old.valid(dict(version=1, session=old.sid, port="c3", requested_at=time.time(), enable=True)))
            target = p.Box(inbox, allow_enable=True)
            target.begin()
            target.touch()
            self.assertIsNone(gui.enqueue_port_off("c2", state, inbox=inbox, toggle=True)[0])
            a, label = gui.enqueue_port_off("c3", state, inbox=inbox, toggle=True)
            self.assertEqual(label, "开启中")
            req = json.loads((inbox/(a[0]+".json")).read_text(encoding="utf-8"))
            self.assertIs(req["enable"], True)
            self.assertTrue(target.valid(req))
            for wrong in (False, 1, "true"):
                self.assertFalse(target.valid({**req, "enable": wrong}))
            device = Fake([fields(3), fields(3), fields(7)])
            asyncio.run(target.service(device))
            self.assertEqual(gui.port_off_reply(a, "c3", inbox=inbox), "已开启")
            asyncio.run(target.service(device))
            self.assertEqual(len(device.writes), 1)
            ports["c3"]["enabled"] = True
            b, _ = gui.enqueue_port_off("c3", state, inbox=inbox, toggle=True)
            self.assertNotIn("enable", json.loads((inbox/(b[0]+".json")).read_text(encoding="utf-8")))
            ports["a"]["enabled"] = None
            self.assertEqual(gui.enqueue_port_off("a", state, inbox=inbox, toggle=True), (None, "开关未知"))


if __name__ == "__main__":
    unittest.main()
