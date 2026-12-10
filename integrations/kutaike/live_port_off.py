"""Optional physical-button C3/A control, OFF or two-way; no HTTP control routes.
This module never connects on import. Existing live_readonly remains unchanged."""
from __future__ import annotations
import asyncio, ctypes, hmac, json, math, os, re, secrets, stat, subprocess, sys, threading, time
from pathlib import Path
import live_readonly as live
from cuktech_ultra.ble_client import CuktechUltraClient
from cuktech_ultra.spec import (SpecOpcode as Op, SpecValueType as Ty, PropertyReadReq as Read,
    PropertyWriteReq as Write, encode_get_properties, encode_set_properties, encode_protocol_exchange)
FLAGS=["--allow-read-query-frames","--physical-off-c3-a"]
TOGGLE_FLAGS=["--allow-read-query-frames","--physical-toggle-c3-a"]
IDS=re.compile("[0-9a-f]{32}")
BITS={"c3":4,"a":8}
MAIL=live.ROOT/"private"/"port-off"
R_STAT={"on","already_on","off","already_off","shared","unavailable","failed"}
GETS=(Read(2,16),Read(2,3),Read(2,4))
def fresh(ts,now):
    return type(ts) in (int,float) and now-5<=ts<=now and math.isfinite(ts)
def mask_ok(mask):
    return type(mask) is int and 0<=mask<=15 and mask&3==3

def safe_target(port,fields,*,enable=False):
    if type(enable) is not bool or port not in BITS or set(fields)!={16,3,4} or not mask_ok(fields[16]): return "unavailable"
    for i in (3,4):
        r=fields[i]
        if type(r) is not int or not 0<=r<=0xffffffff or (r&255) not in (0,1,0x11): return "unavailable"
    if any(fields[i]&255==0x11 for i in (3,4)): return "shared"
    other=fields[4 if port=="c3" else 3]
    if other&255 or other>>16: return "shared"
    enabled=bool(fields[16]&BITS[port])
    target=fields[3 if port=="c3" else 4]
    if not enabled and (target&255 or target>>16): return "unavailable"
    if enabled==enable: return "already_on" if enable else "already_off"
    return "ok"

class Capped(live.Client):
    # CLOSED for control until a real version exchange and authenticated identity are proven.
    cap_ready=False
    uncertain=False
    allow_enable=False
    async def _exchange_protocol_version(self):
        self.cap_ready=False
        tid=self._next_tid()
        try:
            rsp=await self._send_spec_request(encode_protocol_exchange(tid,version=2),tid)
            self.cap_ready=(rsp.opcode==Op.PROTOCOL_EXCHANGE and rsp.tid in (0,tid) and rsp.version==2 and self.is_connected)
            if self.cap_ready:self._spec_version=2
        except Exception: pass
        return self._spec_version
    async def _send_spec_request(self,frame,tid):
        # Not a general SET interface. Inherited READ handler rejects every SET/ACTION.
        if self.cap_ready and self.is_connected and frame==encode_get_properties(tid,list(GETS),version=2):
            return await CuktechUltraClient._send_spec_request(self,frame,tid)
        return await super()._send_spec_request(frame,tid)
    async def mask_fields(self):
        if not self.is_connected or not self.cap_ready or self.uncertain: raise PermissionError()
        tid=self._next_tid(); rsp=await self._send_spec_request(encode_get_properties(tid,list(GETS),version=2),tid)
        if rsp.opcode!=Op.GET_PROPERTIES_RSP or rsp.version!=2 or rsp.tid!=tid or len(rsp.properties)!=3: raise ValueError()
        rv={}
        for row in rsp.properties:
            typ={16:Ty.UINT8,3:Ty.UINT32,4:Ty.UINT32}.get(row.piid)
            if typ is None or row.siid!=2 or row.code!=0 or row.value_type!=typ or row.piid in rv or type(row.value) is not int: raise ValueError()
            rv[row.piid]=row.value
        if set(rv)!={16,3,4} or not mask_ok(rv[16]): raise ValueError()
        return rv
    async def commit_once(self,port,fields,deadline,*,enable=False):
        # Only called from the serialized physical mailbox state machine after two matching reads.
        if not self.is_connected or not self.cap_ready or self.uncertain or self._spec_version!=2 or self._spec_lock.locked(): raise PermissionError()
        if type(enable) is not bool or (enable and not self.allow_enable): raise PermissionError()
        if safe_target(port,fields,enable=enable)!="ok" or time.monotonic()>=deadline: raise PermissionError()
        before=fields[16]; bit=BITS[port]
        after=(before | bit) if enable else (before & ~bit)
        if before ^ after != bit or (before&3)!=(after&3) or bool(after&bit)!=enable: raise PermissionError()
        tid=self._next_tid()
        frame=encode_set_properties(tid,[Write(2,16,Ty.UINT8,after)],version=2)
        # Only this single-target frame enters the underlying encrypted request path.
        # Exactly one logical transaction. Protocol-requested missing-fragment ACK is not a logical retry.
        rsp=await asyncio.wait_for(CuktechUltraClient._send_spec_request(self,frame,tid),timeout=3.0)
        if rsp.tid!=tid or rsp.opcode!=Op.SET_PROPERTIES_RSP or rsp.version!=2 or len(rsp.properties)!=1: raise RuntimeError()
        p=rsp.properties[0]
        if (p.siid,p.piid,p.code)!=(2,16,0): raise RuntimeError()
        return after

async def perform(client,port,deadline,still_valid,*,enable=False):
    if (type(enable) is not bool or (enable and not getattr(client,"allow_enable",False))
            or port not in BITS or not still_valid() or time.monotonic()>=deadline): return "unavailable"
    try:
        a=await client.mask_fields()
        result=safe_target(port,a,enable=enable)
        if result!="ok": return result
        b=await client.mask_fields()
        if b[16]!=a[16]: return "unavailable"
        result=safe_target(port,b,enable=enable)
        if result!="ok": return result
        if not still_valid() or time.monotonic()>=deadline: return "unavailable"
    except Exception: return "unavailable"
    bit=BITS[port]
    expected=(b[16]|bit) if enable else (b[16]&~bit)
    success="on" if enable else "off"

    async def verified():
        reading=await asyncio.wait_for(client.mask_fields(),timeout=2.5)
        return client.is_connected and reading.get(16)==expected

    try:
        if enable:
            acknowledged=await client.commit_once(port,b,deadline,enable=True)
        else:
            acknowledged=await client.commit_once(port,b,deadline)
        if acknowledged==expected and await verified(): return success
    except Exception:
        pass

    # A lost ACK can still mean the switch moved. Only two matching fresh GETs
    # of the entire intended mask may clear that ambiguity. Never resend SET.
    try:
        if await verified() and await verified(): return success
    except Exception:
        pass
    client.uncertain=True
    return "failed"

def plain(p,directory):
    st=p.lstat()
    if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400: raise PermissionError("link")
    if directory:
        if not stat.S_ISDIR(st.st_mode): raise PermissionError("not directory")
    elif not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>1024: raise PermissionError("not a single small file")

def protect_directory(path):
    plain(path.parent,True); plain(path,True)
    # Scope the mailbox to the signed-in user and SYSTEM (no inherited ACEs). Never change parent ACL.
    ps="$ErrorActionPreference='Stop'; $p=$env:KUTAIKE_OFF_MAIL; $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User; $a=New-Object Security.AccessControl.DirectorySecurity; $a.SetAccessRuleProtection($true,$false); foreach($s in @($sid,([Security.Principal.SecurityIdentifier]'S-1-5-18'))){$r=[Security.AccessControl.FileSystemAccessRule]::new($s,'FullControl','ContainerInherit,ObjectInherit','None','Allow'); $a.AddAccessRule($r)}; [System.IO.Directory]::SetAccessControl($p,$a); $v=[System.IO.Directory]::GetAccessControl($p); if(-not $v.AreAccessRulesProtected){exit 1}; $rules=$v.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]); if($rules.Count -ne 2){exit 2}; foreach($r in $rules){if($r.IdentityReference.Value -notin @($sid.Value,'S-1-5-18') -or $r.AccessControlType -ne 'Allow'){exit 3}}"
    subprocess.run([str(Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"),"-NoProfile","-NonInteractive","-Command",ps],env={**os.environ,"KUTAIKE_OFF_MAIL":str(path)},creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=15)

def read_obj(path):
    plain(path,False)
    if os.name=="nt":
        from ctypes import wintypes as W
        import msvcrt
        f=ctypes.WinDLL("kernel32",use_last_error=True).CreateFileW
        f.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,W.LPVOID,W.DWORD,W.DWORD,W.HANDLE]; f.restype=W.HANDLE
        h=f(str(path),0x80000000,1,None,3,0x00200000,None) # no share-delete, OPEN_REPARSE_POINT
        if h==ctypes.c_void_p(-1).value: raise OSError("cannot read mailbox")
        fd=msvcrt.open_osfhandle(h,os.O_RDONLY|os.O_BINARY)
    else: fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>1024 or getattr(st,"st_file_attributes",0)&0x400: raise PermissionError()
        data=f.read(1025)
    if len(data)>1024: raise ValueError()
    def strict(pairs):
        obj=dict(pairs)
        if len(obj)!=len(pairs):raise ValueError()
        return obj
    return json.loads(data,object_pairs_hook=strict)

class Box:
    def __init__(self,path,*,allow_enable=False):
        self.allow_enable=allow_enable is True
        self.path=path; self.sid=None; self.used=set(); self.began=0.; self.last_heartbeat=0.
    def check(self):
        if self.path!=MAIL and self.path.parts[-1]!="port-off": raise PermissionError()
        for p in (self.path.parent.parent,self.path.parent,self.path): plain(p,True)
    def write(self,name,body):
        self.check(); p=self.path/name
        if p.exists() or p.is_symlink(): plain(p,False)
        tmp=self.path/("."+secrets.token_hex(16)+".tmp")
        with tmp.open("xb") as f: f.write(json.dumps(body,separators=(",",":")).encode())
        os.replace(tmp,p)
    def clear(self):
        self.sid=None; self.used.clear(); self.last_heartbeat=0.
        self.check(); p=self.path/"session.json"
        if p.exists(): plain(p,False);p.unlink()
    def begin(self):
        self.clear(); self.sid=secrets.token_hex(16); self.began=time.time()
    def touch(self):
        if self.sid is None: raise RuntimeError()
        now=time.time()
        marker=dict(version=1,session=self.sid,updated_at=now)
        if self.allow_enable: marker["two_way"]=True
        self.write("session.json",marker); self.last_heartbeat=now
    def valid(self,doc):
        now=time.time()
        if type(doc) is not dict: return False
        required={"version","session","port","requested_at"}
        if set(doc)!=required and not (self.allow_enable and set(doc)==required|{"enable"}
                                      and doc["enable"] is True): return False
        return self.sid is not None and type(doc["version"]) is int and doc["version"]==1 and type(doc["session"]) is str and IDS.fullmatch(doc["session"]) is not None and hmac.compare_digest(doc["session"],self.sid) and type(doc["port"]) is str and doc["port"] in BITS and fresh(doc["requested_at"],now) and doc["requested_at"]>=self.began and fresh(self.last_heartbeat,now)
    def take(self):
        self.check()
        if self.sid is None:return
        for p in self.path.iterdir():
            if not p.name.endswith(".json") or IDS.fullmatch(p.stem) is None:continue
            rid=p.stem
            if rid in self.used:continue
            try:
                # Claim/consume before any parsing or wire operation; never follow drop-file links.
                plain(p,False); target=self.path/(".claim-"+rid)
                if target.exists() or target.is_symlink():continue
                p.rename(target); self.used.add(rid)
                try: doc=read_obj(target)
                finally:
                    try: plain(target,False); target.unlink()
                    except OSError: pass
                if self.valid(doc): yield rid,doc
            except (OSError,ValueError,TypeError):continue
    async def service(self,device):
        for rid,doc in self.take():
            deadline=time.monotonic()+max(0.,5-(time.time()-doc["requested_at"]))
            result=await perform(device,doc["port"],deadline,
                                 lambda:self.valid(doc) and device.is_connected and not device.uncertain,
                                 enable=doc.get("enable") is True)
            self.write(rid+".result.json",dict(version=1,session=doc["session"],port=doc["port"],status=result,updated_at=time.time()))
            if device.uncertain: self.clear(); break

async def watch(state,box):
    tries=0
    while True:
        box.clear()
        try: device=Capped(live.Transport(),live.credential())
        except Exception: live.stage("local_credential_unavailable");state.put("offline");return
        device.allow_enable=box.allow_enable
        state.put("connecting")
        fatal=False
        recovering=False
        try:
            await asyncio.wait_for(device.connect(),55)
            while device.is_connected:
                ports=await asyncio.wait_for(device.sample(),16);state.put("ready",ports);live.stage("verified_port_sample");tries=0
                if (device.cap_ready and not device.uncertain
                        and all(type(ports[key].get("enabled")) is bool for key in live.PORTS)
                        and ports["c1"]["enabled"] and ports["c2"]["enabled"]):
                    if box.sid is None:box.begin()
                    box.touch()
                    await box.service(device)
                    if device.uncertain:
                        live.stage("control_recovery_reconnecting")
                        recovering=True
                        break
                elif box.sid is not None:
                    box.clear()
                await asyncio.sleep(1)
        except (PermissionError,live.CryptoError):fatal=True
        except Exception:pass
        finally:
            box.clear()
            state.put("offline")
            try:await asyncio.wait_for(device.disconnect(),5)
            except Exception:pass
        if fatal:return
        if recovering:
            await asyncio.sleep(1)
            continue  # New authenticated connection and mailbox session, never replay.
        tries+=1;await asyncio.sleep(min(60,5*2**min(tries,4)))

def main():
    flags=sys.argv[1:]
    if flags not in (FLAGS,TOGGLE_FLAGS):
        raise SystemExit("Requires --allow-read-query-frames and exactly one physical-button mode")
    live.require_target(live.TARGET)
    class Shell:
        def json(self):return self.state.json()
    sh=Shell()
    # Bind first; if the read-only service owns 18747, exit before touching mailbox, credentials or BLE.
    with live.make_server(18747,sh) as server:
        plain(MAIL.parent.parent,True);plain(MAIL.parent,True);MAIL.mkdir(exist_ok=True)
        protect_directory(MAIL); box=Box(MAIL,allow_enable=flags==TOGGLE_FLAGS);box.clear()
        sh.state=live.Status("live",live.SNAP)
        def run():
            async def worker():
                asyncio.get_running_loop().set_exception_handler(lambda loop,context:None)
                await watch(sh.state,box)
            try:asyncio.run(worker())
            finally:box.clear();sh.state.put("offline")
        threading.Thread(target=run,daemon=True).start()
        try:server.serve_forever()
        finally:box.clear()
if __name__=="__main__": main()
