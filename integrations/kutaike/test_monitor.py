import asyncio
import json
import struct
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path

import monitor as m
from cuktech_ultra.device import build_enter_app_write, encode_port_info
from cuktech_ultra.spec import (
    PropertyReadReq, encode_get_properties, encode_protocol_exchange, encode_set_properties,
)


class GuardTests(unittest.TestCase):
    def test_allowed_only_exact_negotiation_and_telemetry_shape(self):
        m.validate_read_frame(encode_protocol_exchange(9), 9)
        m.validate_read_frame(encode_get_properties(2, m.build_telemetry_reads()), 2)
        for frame, tid in (
            (encode_set_properties(1, [build_enter_app_write()]), 1),
            (encode_get_properties(1, [PropertyReadReq(2, 14)]), 1),
            (encode_get_properties(1, [m.build_telemetry_reads()[0]]*2), 1),
            (encode_protocol_exchange(1) + b"x", 1),
            (encode_protocol_exchange(9), 1),
            (struct.pack("<HHB", 0x2005, 1, 0x05), 1),
        ):
            with self.subTest(frame=frame), self.assertRaises(PermissionError):
                m.validate_read_frame(frame, tid)


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_passes_encryption_and_allowed_queries_no_control(self):
        class Checked(m.MockChargerTransport):
            def _handle_set_properties(self, *args):
                raise AssertionError("no SET may reach transport")
            def _handle_action(self, *args):
                raise AssertionError("no ACTION may reach transport")

        peer = Checked(push_interval=3600)
        client = m.ReadOnlyClient(peer, m.MOCK_DEFAULT_TOKEN, request_timeout=1)
        await client.connect()
        try:
            data = await client.sample()
            self.assertEqual(set(data), set(m.PORTS))
            self.assertEqual(data["c1"]["voltage_v"], 20.0)
            self.assertEqual(data["c1"]["current_a"], 3.2)
            self.assertEqual(data["c1"]["power_w"], 64.0)
            self.assertEqual(data["c1"]["protocol"], "PD")
            self.assertGreater(data["c2"]["power_w"], 0)
            self.assertFalse(data["a"]["active"])
            for method, args in ((client.send_enter_app, ()), (client.set_port_enabled, ("c1", False)),
                                 (client.reset_settings, ()), (client.get_properties, ([PropertyReadReq(2,14)],))):
                with self.subTest(method=method), self.assertRaises(PermissionError):
                    await method(*args)
        finally:
            await client.disconnect()
        self.assertFalse(peer.is_connected)

    async def test_reconnect_after_first_transport_timeout(self):
        created = []
        class Gone(m.MockChargerTransport):
            async def connect(self):
                raise TimeoutError("fixture")
        def factory():
            peer = Gone() if not created else m.MockChargerTransport(push_interval=3600)
            created.append(peer)
            return m.ReadOnlyClient(peer, m.MOCK_DEFAULT_TOKEN, request_timeout=1)
        with tempfile.TemporaryDirectory() as tmp:
            status = m.Status("mock", Path(tmp) / "status.json")
            stop = threading.Event()
            task = asyncio.create_task(m.collect(status, factory, stop, poll=.05))
            try:
                end = time.monotonic() + 5
                while status.data["status"] != "ready" and time.monotonic() < end:
                    await asyncio.sleep(.05)
                self.assertEqual(status.data["status"], "ready")
                self.assertEqual(len(created), 2)
            finally:
                stop.set()
                await asyncio.wait_for(task, 2)

    async def test_combined_pair_not_double_counted(self):
        from cuktech_ultra import ChargerState
        from cuktech_ultra.spec import PropertyValue, SpecValueType
        state = ChargerState()
        c3, a = m.build_telemetry_reads()[2:4]
        state.apply_property(PropertyValue(c3.siid,c3.piid,0,SpecValueType.UINT32,encode_port_info(5.0,3.0,1,0x11)))
        state.apply_property(PropertyValue(a.siid,a.piid,0,SpecValueType.UINT32,encode_port_info(5.0,2.0,1,1)))
        ports = m.sample_ports(state, m.TELEMETRY)
        self.assertEqual(ports["c3"]["combined_with"], "a")
        self.assertEqual(ports["a"]["combined_into"], "c3")
        self.assertIsNone(ports["a"]["power_w"])
        with tempfile.TemporaryDirectory() as tmp:
            status = m.Status("mock", Path(tmp) / "status.json")
            status.put("ready", ports)
            self.assertEqual(status.data["total_w"], 15.0)
            status.put("offline")
            self.assertIsNone(status.data["total_w"])
            self.assertFalse(status.data["ports"])


class HttpTests(unittest.TestCase):
    def test_loopback_read_only_allowlist_headers_and_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            status = m.Status("mock", path)
            with m.make_server(0, status) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                def req(method, route, headers=None):
                    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    try:
                        connection.request(method, route, headers=headers or {})
                        response = connection.getresponse()
                        return response.status, response.headers, response.read()
                    finally:
                        connection.close()
                try:
                    self.assertEqual(server.server_address[0], "127.0.0.1")
                    self.assertEqual(req("GET", "/")[0], 200)
                    self.assertTrue(req("GET", "/app.js")[1]["Content-Type"].startswith("text/javascript"))
                    self.assertEqual(req("GET", "/style.css")[0], 200)
                    self.assertEqual(req("GET", "/api/status", {"Host": "example.test"})[0], 403)
                    self.assertEqual(req("GET", "/api/devices")[0], 404)
                    self.assertEqual(req("POST", "/api/control")[0], 405)
                    self.assertEqual(req("DELETE", "/api/status")[0], 405)
                    self.assertEqual(req("HEAD", "/api/status")[2], b"")
                    code, headers, body = req("GET", "/api/status")
                    self.assertEqual(code, 200)
                    self.assertEqual(headers["Cache-Control"], "no-store")
                    self.assertNotIn("Access-Control-Allow-Origin", headers)
                    self.assertEqual(json.loads(body), json.loads(path.read_bytes()))
                finally:
                    server.shutdown()
                    thread.join(2)
