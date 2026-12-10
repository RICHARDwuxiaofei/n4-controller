"""Local-only, read-only CUKTECH monitor. Default: upstream in-memory simulation."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import struct
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Only the protocol package is imported, never upstream Web/CLI/config loaders.
sys.path.insert(0, str(ROOT / "ref-echoyang"))
from cuktech_ultra import CuktechUltraClient, MOCK_DEFAULT_TOKEN, MockChargerTransport
from cuktech_ultra.ble_client import BleakTransport
from cuktech_ultra.device import (
    TARGET_PDID, UUID_SERVICE_FE95, build_telemetry_reads,
    parse_mibeacon_fe95, protocol_id_to_str,
)
from cuktech_ultra.spec import PropertyReadReq, SpecOpcode

PORTS = ("c1", "c2", "c3", "a")
PORT_ENABLE_READ = PropertyReadReq(2, 16)
ROUTES = {"/", "/app.js", "/style.css", "/api/status"}
TELEMETRY = {(p.siid, p.piid) for p in build_telemetry_reads()}
PORT_MEASUREMENTS = {(p.siid, p.piid) for p in build_telemetry_reads()[:4]}
ADDRESS = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")
TOKEN = re.compile(r"[0-9a-fA-F]{24}")


def validate_read_frame(frame: bytes, tid: int) -> None:
    if len(frame) < 5:
        raise PermissionError("invalid spec frame")
    header, embedded_tid, opcode = struct.unpack_from("<HHB", frame)
    if (header & 0xFFF) != len(frame) or (header >> 12) not in (1, 2) or embedded_tid != tid:
        raise PermissionError("invalid spec header")
    if opcode == SpecOpcode.PROTOCOL_EXCHANGE and len(frame) == 5:
        return
    if opcode == SpecOpcode.GET_PROPERTIES and len(frame) > 5:
        count = frame[5]
        body = frame[6:]
        if 1 <= count <= len(TELEMETRY) and len(body) == 3 * count:
            fields = list(struct.iter_unpack("<BH", body))
            if fields == [(PORT_ENABLE_READ.siid, PORT_ENABLE_READ.piid)]:
                return
            if len(set(fields)) == count and set(fields) <= TELEMETRY:
                return
    raise PermissionError("only version exchange, telemetry and the port-enable GET are allowed")


class ReadOnlyClient(CuktechUltraClient):
    async def connect(self):
        return await super().connect(fetch_initial_state=False)

    async def _send_spec_request(self, frame_bytes, tid):
        validate_read_frame(frame_bytes, tid)
        return await super()._send_spec_request(frame_bytes, tid)

    async def set_properties(self, *args, **kwargs):
        raise PermissionError("charger settings are read-only")

    async def do_action(self, *args, **kwargs):
        raise PermissionError("charger actions are disabled")

    async def send_enter_app(self):
        raise PermissionError("upstream automatic app-entry property write is disabled")

    async def sample(self):
        rows = await self.get_properties(build_telemetry_reads())
        observed = {(p.siid, p.piid) for p in rows if p.code == 0 and p.value is not None}
        if not PORT_MEASUREMENTS <= observed:
            raise ValueError("incomplete four-port sample")
        return sample_ports(self.state, observed)


def sample_ports(state, observed):
    readings = {}
    for i, key in enumerate(PORTS):
        p = state.ports[key]
        protocol_req = build_telemetry_reads()[4 + i // 2]
        name = p.protocol_name if (protocol_req.siid, protocol_req.piid) in observed else "NONE"
        if name in ("NONE", "", "-") and p.protocol_raw:
            name = protocol_id_to_str(p.protocol_raw)
        readings[key] = dict(
            voltage_v=p.voltage_v, current_a=p.current_a, power_w=p.power_w,
            protocol=None if name in ("NONE", "", "-") else name, active=p.active,
        )
    if state.ports["c3"].shared_c3_a:
        readings["c3"]["combined_with"] = "a"
        readings["a"] = dict(voltage_v=None, current_a=None, power_w=None,
                             protocol=None, active=None, combined_into="c3")
    return readings


class StrictTransport(BleakTransport):
    """Never fall back to another device or a direct address-only connection."""

    def __init__(self, address, mac=None):
        super().__init__(address=address)
        self.target_addr = address
        self.mi_mac = mac

    async def _resolve_device(self):
        from bleak import BleakScanner

        def matches(device, advertisement):
            if device.address.upper() != self.target_addr:
                return False
            for uuid, payload in advertisement.service_data.items():
                if uuid.lower() not in (UUID_SERVICE_FE95, "fe95", "0000fe95"):
                    continue
                beacon = parse_mibeacon_fe95(payload)
                if beacon and beacon.pdid == TARGET_PDID:
                    return not self.mi_mac or (beacon.mac or "").upper() == self.mi_mac
            return False

        device = await BleakScanner.find_device_by_filter(matches, timeout=15)
        if device is None:
            raise ConnectionError("target address and AD1204U product ID not seen together")
        return device


class Status:
    def __init__(self, mode, snapshot_path):
        self.mode = mode
        self.path = snapshot_path
        self.lock = threading.Lock()
        self.history = deque(maxlen=60)
        self.data = {}
        self.put("connecting")

    def put(self, status, ports=None):
        now = time.time()
        total = round(sum(p["power_w"] or 0 for p in ports.values()), 1) if ports else None
        with self.lock:
            if ports:
                self.history.append({"t": now, "w": total})
            self.data = {
                "version": 1, "model": "AD1204U", "source": self.mode,
                "status": status, "updated_at": now, "total_w": total,
                "ports": ports or {}, "history": list(self.history),
            }
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_bytes(json.dumps(self.data, allow_nan=False).encode("utf-8"))
                os.replace(tmp, self.path)
            except OSError:
                # HTTP view stays usable if the file is temporarily held open by a reader.
                pass

    def json(self):
        with self.lock:
            return json.dumps(self.data, allow_nan=False).encode("utf-8")


async def collect(status, factory, stop, poll=2.0):
    backoff = 2.0
    while not stop.is_set():
        client = factory()
        status.put("connecting")
        try:
            await asyncio.wait_for(client.connect(), timeout=50)
            while not stop.is_set() and client.is_connected:
                status.put("ready", await asyncio.wait_for(client.sample(), timeout=12))
                backoff = 2.0
                await asyncio.sleep(poll)
        except (OSError, ValueError, PermissionError, TimeoutError, RuntimeError):
            # Never send addresses, auth data, or upstream exceptions to HTTP clients.
            pass
        except Exception as error:
            logging.getLogger("monitor").warning("采样中断：%s", type(error).__name__)
        finally:
            status.put("offline")
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception:
                pass
        for _ in range(int(backoff * 2)):
            if stop.is_set():
                return
            await asyncio.sleep(.5)
        backoff = min(backoff * 2, 30)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def make_server(port, status):
    assets = {"/": ("index.html", "text/html; charset=utf-8"),
              "/app.js": ("app.js", "text/javascript; charset=utf-8"),
              "/style.css": ("style.css", "text/css; charset=utf-8")}
    assets = {route: ((ROOT / "web-readonly" / fn).read_bytes(), mime)
              for route, (fn, mime) in assets.items()}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.serve()

        def do_HEAD(self):
            self.serve()

        def do_POST(self):
            self.send_error(405)

        do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_POST

        def serve(self):
            port = self.server.server_port
            if self.headers.get("Host", "") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.send_error(403)
                return
            if self.path not in ROUTES:
                self.send_error(404)
                return
            body, mime = (status.json(), "application/json") if self.path == "/api/status" else assets[self.path]
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            if self.command == "GET":
                try:
                    self.wfile.write(body)
                except (ConnectionError, OSError):
                    pass

    return LocalServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18745)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--allow-read-query-frames", action="store_true",
                        help="Allow authentication, ACKs, version exchange and telemetry reads encoded as GATT Write; never property writes/actions.")
    args = parser.parse_args()
    if args.live:
        address = os.environ.get("CUKTECH_BLE_ADDRESS", "").strip().upper()
        mac = os.environ.get("CUKTECH_MIBEACON_MAC", "").strip().upper() or None
        token = os.environ.pop("CUKTECH_DEVICE_TOKEN", "")
        if not args.allow_read_query_frames or not ADDRESS.fullmatch(address) or (
            mac and not ADDRESS.fullmatch(mac)
        ) or not TOKEN.fullmatch(token) or token.lower() == MOCK_DEFAULT_TOKEN:
            parser.error("Live needs explicit --allow-read-query-frames, exact observed BLE address and a real 12-byte device token.")
        factory = lambda: ReadOnlyClient(StrictTransport(address, mac), token)
        mode = "live"
    else:
        factory = lambda: ReadOnlyClient(MockChargerTransport(), MOCK_DEFAULT_TOKEN)
        mode = "mock"
    run = ROOT / "runtime"
    run.mkdir(exist_ok=True)
    path_mutex = run / "service.lock"
    try:
        lock = os.open(path_mutex, os.O_EXCL | os.O_CREAT | os.O_WRONLY)
    except FileExistsError:
        parser.error("A monitor already owns runtime/service.lock. If a prior crash left it, verify that process is gone before removing that file.")
    try:
        os.write(lock, str(os.getpid()).encode("ascii"))
        status = Status(mode, run / "status.json")
        with make_server(args.port, status) as server:
            stop = threading.Event()
            worker = threading.Thread(target=lambda: asyncio.run(collect(status, factory, stop)), daemon=True)
            worker.start()
            print(f"{mode}: http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()
                status.put("offline")
                worker.join(2.5)
    finally:
        os.close(lock)
        path_mutex.unlink(missing_ok=True)

if __name__ == "__main__":
    main()
