"""Lost SET confirmation recovery without a second SET (fake devices only)."""
import asyncio
import time
import unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, Mock, patch

import live_port_off as p
from test_port_toggle import Fake, activate, fields


class Recovery(unittest.TestCase):
    def test_lost_ack_but_two_matching_gets_confirm_one_write(self):
        class LostAck(Fake):
            async def commit_once(self, *args, **kwargs):
                await super().commit_once(*args, **kwargs)
                raise TimeoutError()
        d = LostAck([fields(3), fields(3), fields(11), fields(11)])
        self.assertEqual(activate(d, "a"), "on")
        self.assertEqual(d.writes, [("a", 3, 11, True)])
        self.assertFalse(d.uncertain)

    def test_failed_off_confirmation_recovers_only_on_two_full_exact_masks(self):
        for last, status in ((11, "off"), (15, "failed"), (9, "failed"), (3, "failed")):
            with self.subTest(post=last):
                # Initial post-SET read is incomplete; two additional GETs follow.
                d = Fake([fields(15), fields(15), {}, fields(11), fields(last)])
                self.assertEqual(asyncio.run(p.perform(d, "c3", time.monotonic()+3, lambda: True)), status)
                self.assertEqual(d.writes, [("c3", 15, 11, False)])
                self.assertEqual(d.uncertain, status == "failed")

    def test_unresolved_operation_reconnects_and_creates_fresh_session(self):
        async def run():
            made = []
            class Device:
                is_connected = True
                cap_ready = True
                uncertain = False
                async def connect(self): pass
                async def disconnect(self): self.is_connected = False
                async def sample(self):
                    return {port: {"enabled": port in ("c1", "c2", "a")} for port in p.live.PORTS}
            def factory(*_):
                d = Device()
                made.append(d)
                return d
            async def service(device):
                if device is made[0]:
                    device.uncertain = True
                else:
                    raise asyncio.CancelledError()
            box = N(sid=None, allow_enable=True, service=AsyncMock(side_effect=service), touch=Mock())
            generations = []
            def clear(): box.sid = None
            def begin():
                token = object()
                generations.append(token)
                box.sid = token
            box.clear = clear
            box.begin = begin
            state = N(put=Mock())
            with patch.object(p, "Capped", side_effect=factory), patch.object(p.live, "Transport"), \
                 patch.object(p.live, "credential"), patch.object(p.live, "stage"), \
                 patch.object(p.asyncio, "sleep", new_callable=AsyncMock):
                with self.assertRaises(asyncio.CancelledError):
                    await p.watch(state, box)
            self.assertEqual(len(generations), 2)
            self.assertIsNot(generations[0], generations[1])
            self.assertFalse(made[0].is_connected)
            self.assertEqual(box.service.await_count, 2)
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
