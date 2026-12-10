"""C3/A opt-in safety regression. Every device is fake. No Windows BLE or credentials."""
import asyncio, json, os, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch
import live_port_off as p
def fields(mask=15, c3=0,a=0):return {16:mask,3:c3,4:a}
class Fake:
    is_connected=True;uncertain=False
    def __init__(self,seq,exception=None):
        self.seq=list(seq);self.writes=[];self.exception=exception
    async def mask_fields(self):
        v=self.seq.pop(0)
        if isinstance(v,Exception):raise v
        return v
    async def commit_once(self,port,fd,deadline):
        self.writes.append(fd[16]&~p.BITS[port])
        if self.exception:raise self.exception
        return self.writes[-1]
def event(d,port,life=10,allow=True):
    return asyncio.run(p.perform(d,port,time.monotonic()+life,lambda:allow))

class Scope(unittest.TestCase):
    def test_all_masks_both_sides(self):
        for port,bit in p.BITS.items():
            for m in range(16):
                d=Fake([fields(m),fields(m),fields(m&~bit)])
                r=event(d,port)
                if m&3!=3: self.assertEqual((r,d.writes),("unavailable",[]))
                elif not m&bit:self.assertEqual((r,d.writes),("already_off",[]))
                else:
                    self.assertEqual((r,d.writes),("off",[m&~bit]))
                    self.assertEqual((m^d.writes[0],d.writes[0]&3),(bit,3))
    def test_protected_invalid_noop(self):
        for port in ("c1","c2","C3","usb-a","all","",None,42):
            d=Fake([]);self.assertEqual(event(d,port),"unavailable");self.assertFalse(d.writes)
    def test_unknown_and_conflict(self):
        for fd in (fields(31),fields(-1),fields(15,2,0),fields(15,0,3),{16:15},{16:15,3:0x100000000,4:0}):
            for port in p.BITS:
                d=Fake([fd]);self.assertEqual(event(d,port),"unavailable");self.assertFalse(d.writes)
    def test_shared_other_active_including_zero_current(self):
        for port,fd in [("c3",fields(15,0x11)),("a",fields(15,0x11)),("c3",fields(15,0,1)),("a",fields(15,0x32000000))]:
            d=Fake([fd]);self.assertEqual((event(d,port),d.writes),("shared",[]))
    def test_second_read_changed_including_other_bits(self):
        for fd2,code in [(fields(7),"unavailable"),(fields(15,0,1),"shared"),(fields(15,0x11),"shared")]:
            d=Fake([fields(),fd2]);self.assertEqual((event(d,"c3"),d.writes),(code,[]))
    def test_expired_disconnected_incomplete(self):
        for kwargs in [dict(life=-1),dict(allow=False)]:
            d=Fake([]); self.assertEqual((event(d,"a",**kwargs),d.writes),("unavailable",[]))
        d=Fake([fields(),TimeoutError()]);self.assertEqual((event(d,"a"),d.writes),("unavailable",[]))
    def test_no_retry_or_restorative_write(self):
        for d in [Fake([fields(),fields()],TimeoutError()), Fake([fields(),fields(),fields(3)]),Fake([fields(),fields(),TimeoutError()])]:
            self.assertEqual(event(d,"a"),"failed");self.assertEqual(d.writes,[7]);self.assertTrue(d.uncertain)
    def test_read_only_parent_still_rejects_control(self):
        frame=p.encode_set_properties(1,[p.Write(2,16,p.Ty.UINT8,11)],version=2)
        with self.assertRaises(PermissionError):p.live.validate_read_frame(frame,1)

class Mailbox(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)/"private"/"port-off";root.mkdir(parents=True)
        self.box=p.Box(root); self.box.begin();self.box.touch()
    def tearDown(self):self.temp.cleanup()
    def request(self,port="c3",rid=None,**update):
        rid=rid or p.secrets.token_hex(16)
        obj=dict(version=1,session=self.box.sid,port=port,requested_at=time.time()); obj.update(update)
        (self.box.path/(rid+".json")).write_text(json.dumps(obj))
        return rid
    def consume(self,d):asyncio.run(self.box.service(d))
    def test_valid_once_result_then_replayed_id_ignored(self):
        rid=self.request(); d=Fake([fields(),fields(),fields(11)]);self.consume(d);result=p.read_obj(self.box.path/(rid+".result.json"))
        self.assertEqual((d.writes,result["status"],result["port"],result["session"]),([11],"off","c3",self.box.sid))
        self.request(rid=rid);self.consume(d);self.assertEqual(d.writes,[11])
    def test_malformed_never_delivered(self):
        self.request(port="c1");self.request(port="c2");self.request(requested_at=time.time()-10);self.request(requested_at=time.time()+50);self.request(version=True);self.request(extra="unsafe");self.request(session="0"*32);self.request(rid="user-data");self.request(rid='a'*32,requested_at=float("nan"))
        self.assertEqual(list(self.box.take()),[])
    def test_old_session_after_reconnect_not_replayed(self):
        self.request(); self.box.begin(); self.box.touch(); self.assertEqual(list(self.box.take()),[])
    def test_disconnect_after_request_does_not_write(self):
        rid=self.request(); d=Fake([]);d.is_connected=False;self.consume(d)
        self.assertEqual(p.read_obj(self.box.path/(rid+".result.json"))["status"],"unavailable");self.assertFalse(d.writes)
    def test_fourth_off_ack_unknown_invalidates_session(self):
        rid=self.request(port="a");d=Fake([fields(),fields()],TimeoutError());self.consume(d)
        self.assertEqual(p.read_obj(self.box.path/(rid+".result.json"))["status"],"failed");self.assertIsNone(self.box.sid)
    def test_hardlink_outside_not_consumed(self):
        outside=self.box.path.parent/"keep";outside.write_text("untouched")
        try:os.link(outside,self.box.path/("1"*32+".json"))
        except OSError:self.skipTest("no hardlink support")
        self.assertEqual(list(self.box.take()),[]);self.assertEqual(outside.read_text(),"untouched")
    def test_symbolic_drop_not_followed(self):
        outside=self.box.path.parent/"keep";outside.write_text("untouched")
        try:(self.box.path/("1"*32+".json")).symlink_to(outside)
        except OSError:self.skipTest("Windows symlink creation not permitted")
        self.assertEqual(list(self.box.take()),[]);self.assertEqual(outside.read_text(),"untouched")
    def test_windows_junction_mailbox_rejected(self):
        if os.name!="nt": self.skipTest("NTFS only")
        import _winapi
        dest=self.box.path.parent/"elsewhere"; dest.mkdir()
        link=self.box.path/"link"; _winapi.CreateJunction(str(dest),str(link))
        try:
            with self.assertRaises(PermissionError):p.plain(link,True)
        finally: link.rmdir()
        self.assertTrue(dest.is_dir())

    def test_user_only_acl_on_test_dir(self):
        if os.name!="nt":self.skipTest("Windows ACL")
        p.protect_directory(self.box.path)
        self.box.touch(); self.assertEqual(p.read_obj(self.box.path/"session.json")["session"],self.box.sid)

class Gate(unittest.TestCase):
    def test_live_port_busy_never_opens_mailbox_or_ble(self):
        with patch.object(p.live,"TARGET","fixture-target"), patch.object(p.sys,"argv",["live_port_off.py",*p.FLAGS]), patch.object(p.live,"make_server",side_effect=OSError("simulated port in use")), patch.object(p,"protect_directory") as acl,patch.object(p.live,"credential") as cred,patch.object(p.live,"Transport") as transport:
            with self.assertRaises(OSError):p.main()
            acl.assert_not_called();cred.assert_not_called();transport.assert_not_called()
    def test_unsolicited_no_flag_no_server(self):
        with patch.object(p.sys,"argv",["live_port_off.py"]),patch.object(p.live,"make_server") as srv:
            with self.assertRaises(SystemExit):p.main()
            srv.assert_not_called()

class FakeClient(p.Capped):
    def __init__(self):
        self.cap_ready=True; self._spec_version=2; self._spec_lock=asyncio.Lock();self._tid=7
    @property
    def is_connected(self):return True
class Wire(unittest.TestCase):
    def test_no_unrestricted_set_or_action(self):
        d=FakeClient()
        for mask in range(16):
            frame=p.encode_set_properties(7,[p.Write(2,16,p.Ty.UINT8,mask)],version=2)
            with self.assertRaises(PermissionError):asyncio.run(d._send_spec_request(frame,7))
        for frame in (p.encode_set_properties(7,[p.Write(2,14,p.Ty.UINT8,2)],version=2),p.encode_get_properties(7,[p.Read(2,12)],version=2)):
            with self.assertRaises(PermissionError):asyncio.run(d._send_spec_request(frame,7))
    def test_only_single_exact_allowed_set_and_ack(self):
        for name,nextmask in (("a",7),("c3",11)):
            c=FakeClient()
            response=N(tid=7,version=2,opcode=p.Op.SET_PROPERTIES_RSP,properties=[N(siid=2,piid=16,code=0)])
            with patch.object(p.CuktechUltraClient,"_send_spec_request",new=AsyncMock(return_value=response)) as fake:
                self.assertEqual(asyncio.run(c.commit_once(name,fields(),time.monotonic()+1)),nextmask)
                fake.assert_awaited_once_with(c,p.encode_set_properties(7,[p.Write(2,16,p.Ty.UINT8,nextmask)],version=2),7)
    def test_wrong_tid_property_ack_rejected(self):
        for tid,siid,piid,code in ((8,2,16,0),(7,2,14,0),(7,2,16,1),(7,1,16,0)):
            d=FakeClient(); rsp=N(tid=tid,version=2,opcode=p.Op.SET_PROPERTIES_RSP,properties=[N(siid=siid,piid=piid,code=code)])
            with patch.object(p.CuktechUltraClient,"_send_spec_request",new=AsyncMock(return_value=rsp)):
                with self.assertRaises(RuntimeError): asyncio.run(d.commit_once("a",fields(),time.monotonic()+2))
    def test_expired_ready_or_locked_rejected(self):
        for attr in ("cap_ready","uncertain","_spec_version","_spec_lock"):
            d=FakeClient()
            if attr=="cap_ready":d.cap_ready=False
            if attr=="uncertain":d.uncertain=True
            if attr=="_spec_version":d._spec_version=1
            if attr=="_spec_lock":asyncio.run(d._spec_lock.acquire())
            with self.assertRaises(PermissionError):asyncio.run(d.commit_once("a",fields(),time.monotonic()+2))
    def test_proof_duplicate_missing_wrong_type_rejected(self):
        good=[N(siid=2,piid=k,code=0,value=15 if k==16 else 0,value_type=p.Ty.UINT8 if k==16 else p.Ty.UINT32) for k in (16,3,4)]
        for rows in (good,good[:2],good[:2]+[good[1]], [good[0],good[1],N(siid=2,piid=4,code=0,value=0,value_type=p.Ty.UINT8)]):
            c=FakeClient(); rsp=N(tid=7,version=2,opcode=p.Op.GET_PROPERTIES_RSP,properties=rows)
            with patch.object(p.CuktechUltraClient,"_send_spec_request",new=AsyncMock(return_value=rsp)):
                if rows==good:self.assertEqual(asyncio.run(c.mask_fields()),fields())
                else:
                    with self.assertRaises(ValueError):asyncio.run(c.mask_fields())
if __name__=="__main__":unittest.main()
