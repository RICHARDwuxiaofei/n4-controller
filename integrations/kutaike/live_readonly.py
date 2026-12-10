"""Windows-only AD1204U live read-only monitor: no cloud or control surface."""
from __future__ import annotations
import asyncio, ctypes as C, json, logging, os, re, sys, threading, time
from ctypes import wintypes as W
from pathlib import Path
from monitor import (ROOT, PORTS, PORT_ENABLE_READ, ReadOnlyClient, StrictTransport, Status, make_server,
                     MOCK_DEFAULT_TOKEN, TOKEN, validate_read_frame)
from cuktech_ultra.ble_client import AUTH_CMD_LOGIN_START
from cuktech_ultra.device import (UUID_CHAR_AUTH_CTRL,UUID_CHAR_AUTH_DATA,UUID_CHAR_SPEC_CMD,UUID_CHAR_SPEC_NOTIFY,
                                 UUID_CHAR_FIRMWARE, UUID_SERVICE_FE95,TARGET_PDID,parse_mibeacon_fe95)
from cuktech_ultra.parcel import ACK_SUCCESS,ACK_READY,ACK_SINGLE_SUCCESS,ACK_RETRANSMIT_PREFIX
from cuktech_ultra.crypto import CryptoError
from cuktech_ultra.spec import SpecOpcode, SpecValueType, encode_get_properties
from device_target import configured_mac, require_target
TARGET=configured_mac()
SNAP=ROOT/"runtime"/"status-live.json"
DIAG=ROOT/"runtime"/"live-connection-stage.json"
logging.disable(logging.CRITICAL)
def stage(label, error=None):
    obj={"at":time.time(),"stage":label}
    if error: obj["error_type"]=error
    tmp=DIAG.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(obj),encoding="ascii"); os.replace(tmp, DIAG)
    except OSError: pass

def credential():
    # Windows DPAPI: non-interactive, current-user, plaintext never in argv, files or environment.
    class Blob(C.Structure):
        _fields_=[("n",W.DWORD),("p",C.POINTER(C.c_ubyte))]
    data=(ROOT/"private"/"ad1204u-standardauth.dpapi").read_bytes()
    if not 16<=len(data)<=4096: raise ValueError("invalid sealed file")
    a=(C.c_ubyte*len(data)).from_buffer_copy(data); src=Blob(len(data),a); out=Blob()
    api=C.WinDLL("crypt32",use_last_error=True).CryptUnprotectData
    api.argtypes=[C.POINTER(Blob),C.c_void_p,C.c_void_p,C.c_void_p,C.c_void_p,W.DWORD,C.POINTER(Blob)];api.restype=W.BOOL
    if not api(C.byref(src),None,None,None,None,1,C.byref(out)): raise RuntimeError("sealed data unavailable")
    free=C.WinDLL("kernel32").LocalFree; free.argtypes=[C.c_void_p];free.restype=C.c_void_p
    try:
        if out.n!=24: raise ValueError("invalid device credential length")
        token=C.string_at(out.p,out.n).decode("ascii")
        if not TOKEN.fullmatch(token) or len(set(token.lower()))==1 or token.lower()==MOCK_DEFAULT_TOKEN.lower(): raise ValueError("invalid device credential")
        return token
    finally:
        C.memset(out.p,0,out.n); free(C.cast(out.p,C.c_void_p))

class NoTarget(Exception): pass
class Transport(StrictTransport):
    def __init__(self): super().__init__(TARGET)
    async def _resolve_device(self):
        from bleak import BleakScanner
        def ok(dev,ad):
            if dev.address.upper()!=TARGET: return False
            for uid,payload in ad.service_data.items():
                if uid.lower() not in (UUID_SERVICE_FE95,"fe95","0000fe95"): continue
                b=parse_mibeacon_fe95(payload)
                if b and b.pdid==TARGET_PDID and (not b.mac or b.mac.upper()==TARGET): return True
            return False
        stage("scan_exact_mac_and_product")
        d=await BleakScanner.find_device_by_filter(ok,timeout=15,scanning_mode="active")
        if d is None: raise NoTarget("No matching advertisement")
        stage("exact_advertisement_seen_opening_gatt")
        return d
    async def start_notify(self,uid,cb):
        if uid not in (UUID_CHAR_AUTH_CTRL,UUID_CHAR_AUTH_DATA,UUID_CHAR_SPEC_CMD,UUID_CHAR_SPEC_NOTIFY): raise PermissionError()
        return await super().start_notify(uid,cb)
    async def read_gatt_char(self,uid):
        if uid!=UUID_CHAR_FIRMWARE: raise PermissionError()
        return await super().read_gatt_char(uid)
    async def write_gatt_char(self,uid,data,response=False):
        if uid==UUID_CHAR_AUTH_CTRL and data==AUTH_CMD_LOGIN_START: pass
        elif uid in (UUID_CHAR_AUTH_DATA,UUID_CHAR_SPEC_CMD): pass # auth framing / validated plain request before encryption
        elif uid==UUID_CHAR_SPEC_NOTIFY and (data in (ACK_SUCCESS,ACK_READY,ACK_SINGLE_SUCCESS) or len(data)==6 and data.startswith(ACK_RETRANSMIT_PREFIX)): pass
        else: raise PermissionError("non-allowlisted GATT path")
        return await super().write_gatt_char(uid,data,response=response)

def decode_live_ports(rows):
    # Use only these solicited GET replies, never an earlier notification or stale enum.
    if len({(r.siid,r.piid) for r in rows})!=len(rows): raise ValueError("duplicate property")
    vals={r.piid:r.value for r in rows if r.siid==2 and r.code==0 and isinstance(r.value,int) and not isinstance(r.value,bool) and 0<=r.value<=0xffffffff}
    if any(i not in vals for i in (1,2,3,4)): raise ValueError("missing measurement")
    out={}
    for i,name in enumerate(("c1","c2","c3","a"),1):
        raw=vals[i]; status=raw&255
        # ref-kairui state_protocol_v2: [status, PDO/status-code, current/10, voltage/10].
        # The second byte is NOT a negotiated protocol number, even if it resembles one.
        v=((raw>>24)&255)/10; a=((raw>>16)&255)/10; active=bool(status or v or a)
        auth=vals.get(17 if i<3 else 18)
        pid=None if auth is None else (auth>>(24 if i%2==1 else 8))&255
        # Only PIID17/18; never guess a protocol from voltage or from 2.1..2.4.
        names={1:"5V",2:"5V",3:"QC",4:"AFC",5:"FCP",6:"SCP",7:"PD",8:"PPS",9:"PPS",10:"UFCS"}
        if i>=3: names.update({0x70:"QC",0x80:"PD"})
        out[name]={"voltage_v":v,"current_a":a,"power_w":round(v*a,1),"active":active,"protocol":names.get(pid) if active else None}
    if vals[3]&255==0x11:
        out["c3"]["combined_with"]="a"
        out["a"]={"voltage_v":None,"current_a":None,"power_w":None,"active":None,"protocol":None,"combined_into":"c3"}
    return out

def decode_enable_mask(reply, tid):
    """Use only a verified, solicited UINT8 reply; don't infer state from watts."""
    if (reply.tid != tid or reply.version != 2 or reply.opcode != SpecOpcode.GET_PROPERTIES_RSP
            or len(reply.properties) != 1):
        return None
    row = reply.properties[0]
    if ((row.siid, row.piid, row.code, row.value_type) != (2, 16, 0, SpecValueType.UINT8)
            or type(row.value) is not int or not 0 <= row.value <= 15):
        return None
    return row.value


class Client(ReadOnlyClient):
    async def _read_enable_mask(self):
        if self._spec_version != 2:
            return None
        tid = self._next_tid()
        frame = encode_get_properties(tid, [PORT_ENABLE_READ], version=2)
        try:
            reply = await asyncio.wait_for(self._send_spec_request(frame, tid), timeout=2.5)
        except PermissionError:
            raise
        except (TimeoutError, OSError, ValueError, RuntimeError):
            return None
        return decode_enable_mask(reply, tid)

    async def sample(self):
        from cuktech_ultra.device import build_telemetry_reads
        ports = decode_live_ports(await self.get_properties(build_telemetry_reads()))
        # Keep metering usable when a firmware version doesn't return the optional switch state.
        mask = await self._read_enable_mask()
        for i, port in enumerate(PORTS):
            ports[port]["enabled"] = None if mask is None else bool(mask & (1 << i))
        return ports
    async def _perform_standard_auth_login(self):
        stage("gatt_connected_begin_standardauth")
        await super()._perform_standard_auth_login()
        stage("standardauth_verified")
    async def _exchange_protocol_version(self):
        stage("authenticated_spec_exchange")
        return await super()._exchange_protocol_version()

async def loop(state):
    n=0
    while True:
        try: client=Client(Transport(),credential())
        except Exception as e:
            stage("local_credential_unavailable",type(e).__name__); state.put("offline"); return
        state.put("connecting")
        fatal=False
        try:
            await asyncio.wait_for(client.connect(),timeout=55)
            while client.is_connected:
                try: stage("authenticated_reading_six_telemetry_fields"); ports=await asyncio.wait_for(client.sample(),timeout=16)
                except ValueError:
                    stage("four_port_reply_incomplete"); raise
                state.put("ready",ports); stage("verified_port_sample"); n=0
                await asyncio.sleep(2)
        except (PermissionError,CryptoError) as e:
            stage("authorization_or_read_guard_denied",type(e).__name__); fatal=True
        except NoTarget:
            stage("exact_advertisement_not_seen")
        except Exception as e:
            try: previous=json.loads(DIAG.read_text(encoding="ascii")).get("stage","unknown")
            except Exception: previous="unknown"
            stage("failed_at_"+previous,type(e).__name__)
        finally:
            state.put("offline")
            try: await asyncio.wait_for(client.disconnect(),timeout=5)
            except Exception: pass
        if fatal: return
        n+=1; await asyncio.sleep(min(60,5*2**min(n,4)))

def main():
    require_target(TARGET)
    if sys.argv[1:]!=["--allow-read-query-frames"]: raise SystemExit("Explicit read-query consent flag required")
    (ROOT/"runtime").mkdir(exist_ok=True)
    # Bind the exclusive dedicated live port before touching the snapshot or contacting BLE.
    class Shell:
        def json(self): return self.state.json()
    shell=Shell()
    with make_server(18747,shell) as server:
        shell.state=Status("live",SNAP)
        def worker():
            async def serve_ble():
                asyncio.get_running_loop().set_exception_handler(lambda loop,context: None)
                await loop(shell.state)
            try: asyncio.run(serve_ble())
            except Exception as e: stage("live_worker_stopped",type(e).__name__); shell.state.put("offline")
        worker_thread=threading.Thread(target=worker,daemon=True);worker_thread.start()
        server.serve_forever()
if __name__=="__main__": main()
