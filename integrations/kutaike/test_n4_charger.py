import io
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json

from PIL import Image
import n4_charger as n4

ROOT = Path(__file__).resolve().parent


class RendererTests(unittest.TestCase):
    def test_one_full_width_banner_and_only_one_power_key(self):
        _, renderer = n4.load_n4(ROOT.parents[1])
        from src.protocol import FULL_STRIP_JPEG_LIMIT
        state = {
            "source": "live", "total_w": 92.3,
            "ports": {
                "c1": dict(voltage_v=20.0,current_a=3.2,power_w=64.0,active=True,protocol="PD"),
                "c2": dict(voltage_v=9.1,current_a=2.1,power_w=19.1,active=True,protocol="PPS"),
                "c3": dict(voltage_v=5,current_a=1.84,power_w=9.2,active=True,combined_with="a"),
                "a": dict(active=True,combined_into="c3"),
            },
        }
        keys, banner = n4.frames(state, renderer)
        self.assertEqual(set(keys), {n4.TOTAL_KEY})
        self.assertEqual(Image.open(io.BytesIO(keys[n4.TOTAL_KEY])).size, (112, 112))
        self.assertLessEqual(len(banner), FULL_STRIP_JPEG_LIMIT)
        with Image.open(io.BytesIO(banner)) as raw_img:
            self.assertEqual(raw_img.size, (800, 112))
            img = raw_img.convert("RGB").rotate(180)
            # All four regions include foreground text; all former seams have background.
            for x in (0, 200, 400, 600):
                colors = img.crop((x + 8, 10, x + 184, 101)).getextrema()
                self.assertGreater(colors[0][1], 140)
            for x in (176, 200, 376, 400, 576, 600, 776):
                self.assertGreaterEqual(max(img.getpixel((x, 110))), 19)

    def test_stale_state_no_cached_values(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "status.json"
            p.write_text(json.dumps({"source":"mock","status":"ready","updated_at":time.time()-9,
                                      "version":1,"total_w":99,"ports":{}}))
            self.assertEqual(n4.snapshot(p), {"source":"mock","ports":{}})

    def test_live_reader_never_accepts_demo_and_handles_live(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "status-live.json"
            state = {"source":"mock", "status":"ready", "updated_at":time.time(), "version":1,
                     "total_w":34.1, "ports":{key:{} for key in n4.PORTS}}
            p.write_text(json.dumps(state))
            self.assertEqual(n4.snapshot(p, expected_source="live"), {})
            state["source"] = "live"
            p.write_text(json.dumps(state))
            self.assertEqual(n4.snapshot(p, expected_source="live")["total_w"], 34.1)

    def test_only_charger_page_reads_and_sends_single_banner(self):
        class Stub:
            def _current_profile(self):
                return {"pages": [{"name": "Existing"}]}
            def _current_page_data(self):
                return self._current_profile()["pages"][self.page]
            def _tick_player(self, sd):
                pass
            def _emit_snapshot(self):
                pass
            def render_strip_slot(self, sd, slot, refresh=True):
                sd.calls.append(("stock-slot", slot, refresh))
            def render_all_strips(self, sd, refresh=True):
                sd.calls.append(("stock-all", refresh))
        class Screen:
            def __init__(self):
                self.calls = []
            def set_key_image(self, key, image, refresh=True):
                self.calls.append(("key", key, refresh))
            def set_strip_banner(self, image, refresh=True):
                self.calls.append(("banner", image, refresh))
            def refresh(self):
                self.calls.append(("refresh",))
        app = n4.mixin(SimpleNamespace(N4App=Stub), None)()
        screen = Screen()
        fake = ({n4.TOTAL_KEY: b"key"}, b"wide-banner")
        with patch.object(n4, "snapshot", return_value={}) as read, patch.object(n4, "frames", return_value=fake):
            app.page = 0
            self.assertEqual(app._current_page_data()["name"], "Existing")
            app._tick_player(screen)
            app.render_all_strips(screen)
            self.assertEqual(read.call_count, 0)
            self.assertEqual(screen.calls, [("stock-all", True)])
            screen.calls.clear()
            app.page = 1
            self.assertEqual(app._current_page_data()["name"], n4.PAGE_NAME)
            self.assertEqual(app._current_page_data()["knobs"], {})
            app.render_all_strips(screen, refresh=False)
            app.render_strip_slot(screen, 4)
            app._tick_player(screen)
            app._tick_player(screen)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(screen.calls, [("banner", b"wide-banner", False), ("key", n4.TOTAL_KEY, False), ("refresh",)])
            app.page = 0
            app.render_all_strips(screen)
            self.assertEqual(screen.calls[-1], ("stock-all", True))

    def _click_fixture(self, *, toggle=True, active=True):
        class Stock:
            def _current_profile(self):
                return {"pages": [{"name": "Stock"}]}
            def _current_page_data(self):
                return self._current_profile()["pages"][self.page]
            def handle_knob_press(self, sd, knob, pressed):
                sd.append(("knob", knob, pressed))
            def handle_touch_tap(self, sd, zone):
                sd.append(("touch", zone))
            def _switch_page(self, sd, page):
                self.page = page
        state = dict(source="live", status="ready", ports={
            "c3": {"enabled": True}, "a": {"enabled": False},
        })
        instance = n4.mixin(SimpleNamespace(N4App=Stock), None, lambda: state,
                            allow_port_off=active and not toggle, allow_port_toggle=active and toggle)()
        instance.page = 1
        return instance, state, []

    def test_single_release_and_burst_never_send_but_real_double_press_does(self):
        app, state, stock = self._click_fixture()
        with patch.object(n4, "control_session", return_value="s"), \
             patch.object(n4, "enqueue_port_off", return_value=(("d"*32, "a"*32, 12), "queued")) as enqueue, \
             patch.object(n4.time, "monotonic") as mono:
            mono.return_value = 10
            app.handle_knob_press(stock, 3, True)
            self.assertEqual(app._read_charger_display(10)["_off_notice"]["c3"], "再按关闭")
            for stamp in (10.05, 10.10, 10.15):
                mono.return_value = stamp
                app.handle_knob_press(stock, 3, True)
                app.handle_knob_press(stock, 3, False)
            self.assertEqual(enqueue.call_count, 0)
            mono.return_value = 10.40
            app.handle_knob_press(stock, 3, True)
            enqueue.assert_called_once_with("c3", state, toggle=True, expected_enabled=True, expected_session="s")
            mono.return_value = 10.65
            app.handle_knob_press(stock, 3, True)
            self.assertEqual(enqueue.call_count, 1)

    def test_other_knob_timeout_touch_and_page_cancel(self):
        app, state, stock = self._click_fixture()
        with patch.object(n4, "control_session", return_value="s"), \
             patch.object(n4, "enqueue_port_off", return_value=(None, "test")) as enqueue, \
             patch.object(n4.time, "monotonic") as mono:
            def tap(stamp, knob):
                mono.return_value = stamp
                app.handle_knob_press(stock, knob, True)
            tap(10.0, 3)
            tap(10.3, 4)
            self.assertEqual(app._read_charger_display(10.3)["_off_notice"], {"a": "再按开启"})
            self.assertEqual(app._read_charger_display(11.21)["_off_notice"], {})
            tap(11.4, 4)
            app.handle_touch_tap(stock, 4)
            app.handle_touch_tap(stock, 4)
            tap(11.7, 4)
            app._switch_page(stock, 0)
            app._switch_page(stock, 1)
            tap(12.0, 4)
            tap(12.25, 1)
            tap(12.5, 4)
            self.assertEqual(enqueue.call_count, 0)
            tap(12.75, 4)
            enqueue.assert_called_once_with("a", state, toggle=True, expected_enabled=False, expected_session="s")
            self.assertEqual(stock, [])
            app._switch_page(stock, 0)
            app.handle_touch_tap(stock, 4)
            app.handle_knob_press(stock, 3, True)
            self.assertEqual(stock, [("touch", 4), ("knob", 3, True)])

    def test_changed_state_or_session_requires_new_pair(self):
        app, state, stock = self._click_fixture()
        with patch.object(n4, "control_session", return_value="old") as session, \
             patch.object(n4, "enqueue_port_off", return_value=(None, "test")) as enqueue, \
             patch.object(n4.time, "monotonic") as mono:
            mono.return_value = 10
            app.handle_knob_press(stock, 3, True)
            state["ports"]["c3"]["enabled"] = False
            mono.return_value = 10.2
            app.handle_knob_press(stock, 3, True)
            session.return_value = "new"
            mono.return_value = 10.4
            app.handle_knob_press(stock, 3, True)
            self.assertEqual(enqueue.call_count, 0)
            mono.return_value = 10.6
            app.handle_knob_press(stock, 3, True)
            enqueue.assert_called_once_with("c3", state, toggle=True, expected_enabled=False, expected_session="new")

    def test_read_only_remains_read_only_legacy_off_requires_double_press(self):
        readonly, _, stock = self._click_fixture(active=False)
        off, state, _ = self._click_fixture(toggle=False)
        with patch.object(n4, "control_session", return_value="s"), \
             patch.object(n4, "enqueue_port_off", return_value=(None, "test")) as enqueue, \
             patch.object(n4.time, "monotonic") as mono:
            mono.return_value = 10
            readonly.handle_knob_press(stock, 3, True)
            off.handle_knob_press(stock, 3, True)
            mono.return_value = 10.3
            readonly.handle_knob_press(stock, 3, True)
            self.assertEqual(enqueue.call_count, 0)
            off.handle_knob_press(stock, 3, True)
            enqueue.assert_called_once_with("c3", state, toggle=False, expected_enabled=True, expected_session="s")

    def test_mailbox_blocks_other_ports_shared_and_stale_sessions(self):
        with TemporaryDirectory() as tmp:
            inbox=Path(tmp) / "private" / "port-off"
            inbox.mkdir(parents=True)
            session="1"*32
            (inbox/"session.json").write_text(json.dumps(dict(version=1,session=session,updated_at=100)))
            ports={"c1":{"active":True},"c2":{"active":True},"c3":{"active":True},"a":{"active":False}}
            live=dict(source="live",status="ready",updated_at=100,ports=ports)
            for p in ("c1","c2","other"):
                self.assertIsNone(n4.enqueue_port_off(p,live,inbox=inbox,now=101)[0])
            self.assertIsNone(n4.enqueue_port_off("a",live,inbox=inbox,now=101)[0])
            self.assertIsNone(n4.enqueue_port_off("c3",live,inbox=inbox,now=111)[0])
            self.assertIsNone(n4.enqueue_port_off("c3",{**live,"source":"mock"},inbox=inbox,now=101)[0])
            req, _ = n4.enqueue_port_off("c3",live,inbox=inbox,now=101)
            self.assertIsNotNone(req)
            request_id, s, ts = req
            self.assertEqual(s,session)
            self.assertEqual(json.loads((inbox/f"{request_id}.json").read_text()),dict(version=1,session=session,port="c3",requested_at=ts))
            self.assertIsNone(n4.port_off_reply(req,"c3",inbox=inbox,now=102))
            (inbox/f"{request_id}.result.json").write_text(json.dumps(dict(version=1,session=session,port="a",status="off",updated_at=102)))
            self.assertIsNone(n4.port_off_reply(req,"c3",inbox=inbox,now=102))
            (inbox/f"{request_id}.result.json").write_text(json.dumps(dict(version=1,session=session,port="c3",status="off",updated_at=102)))
            self.assertEqual(n4.port_off_reply(req,"c3",inbox=inbox,now=102),n4.OFF_LABELS["off"])

    def test_insert_at_second_keeps_existing_pages(self):
        class Stock:
            def _current_profile(self):
                return {"pages":[{"name":"One"},{"name":"Two"},{"name":"Three"}]}
        s=SimpleNamespace(N4App=Stock)
        app=n4.mixin(s,None,start_on_charger=True,charger_slot=2)()
        self.assertEqual(app.page,1)
        self.assertEqual([p["name"] for p in app._current_profile()["pages"]],
                         ["One",n4.PAGE_NAME,"Two","Three"])
        self.assertEqual([p["name"] for p in n4.mixin(s,None)()._current_profile()["pages"]],
                         ["One","Two","Three",n4.PAGE_NAME])
