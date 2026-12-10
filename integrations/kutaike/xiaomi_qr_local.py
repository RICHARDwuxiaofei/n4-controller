"""Loopback-only, opt-in Xiaomi sign-in for the single observed AD1204U; no BLE access."""
from __future__ import annotations
import hashlib, hmac, html, importlib, io, json, os, re, secrets, sys, threading, time, types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
REF = ROOT / "ref-echoyang" / "cuktech_ultra"
EXPECTED_HASH = "0850bd933b65b2c5aeeed59a90a5b57482e2caf2673b18606dbe50b00b703b33"
HOST, PORT = "127.0.0.1", 18746
ORIGIN = f"http://{HOST}:{PORT}"
from device_target import configured_mac, require_target
MODEL, MAC = "njcuk.fitting.ad1204", configured_mac()
OUT = ROOT / "private" / "ad1204u-standardauth.dpapi"
ALLOWED = {"account.xiaomi.com","ak.account.xiaomi.com","lp.account.xiaomi.com","ak.lp.account.xiaomi.com","sts.api.io.mi.com","api.io.mi.com"}
QR_HOSTS = {"account.xiaomi.com","ak.account.xiaomi.com"}
LP_HOSTS = {"lp.account.xiaomi.com","ak.lp.account.xiaomi.com"}
CSRF = secrets.token_urlsafe(32)
lock = threading.RLock()
status, png = "ready", b""
last_action = time.monotonic()

def safe_url(raw, hosts=ALLOWED):
    u = urlsplit(str(raw))
    h = u.hostname or ""
    # Xiaomi distributes QR sessions between edge labels (e.g. c3 / ak).
    account_edge = bool(re.fullmatch(r"[a-z0-9-]{1,20}\.account\.xiaomi\.com", h))
    poll_edge = bool(re.fullmatch(r"[a-z0-9-]{1,20}\.lp\.account\.xiaomi\.com", h))
    ok = h in hosts or (hosts in (ALLOWED,QR_HOSTS) and account_edge) or (hosts in (ALLOWED,LP_HOSTS) and poll_edge)
    return bool(u.scheme == "https" and ok and u.port in (None,443) and not u.username and not u.password and not u.fragment)

def guard(request):
    if not safe_url(str(request.url)):
        raise ValueError("Unapproved HTTPS destination")
    if request.method != "GET" and not (request.method == "POST" and request.url.host=="api.io.mi.com" and request.url.path=="/app/home/device_list"):
        raise ValueError("Unapproved operation")

def load_client():
    if hashlib.sha256((REF/"xiaomi_cloud.py").read_bytes()).hexdigest() != EXPECTED_HASH:
        raise ValueError("Unverified source")
    # Import only the reviewed cloud module; never initialize the upstream BLE package.
    ns = types.ModuleType("_ad1204_qr"); ns.__path__ = [str(REF)]; sys.modules[ns.__name__]=ns
    cls = importlib.import_module("_ad1204_qr.xiaomi_cloud").XiaomiCloudQRClient
    c = cls(server="cn")
    c._http.event_hooks["request"].append(guard)
    return c

class ExactDeviceError(Exception): pass
class FormatError(Exception): pass
class StageError(Exception): pass

def select_token(data):
    if data.get("code", 0) != 0:
        raise StageError()
    getmac = lambda x: re.sub("[:-]", "", str(x)).upper()
    matches = [i for i in (data.get("result") or {}).get("list",[]) if i.get("model") == MODEL and getmac(i.get("mac")) == getmac(MAC)]
    if len(matches) != 1: raise ExactDeviceError()
    t = str(matches[0].get("token",""))
    if not re.fullmatch(r"[\da-fA-F]{24}",t,re.ASCII) or len(set(t.lower())) == 1:
        raise FormatError()
    return t

def seal(t):
    import win32crypt
    b = win32crypt.CryptProtectData(t.encode("ascii"), "AD1204U-StandardAuth", None,None,None,1)
    if win32crypt.CryptUnprotectData(b,None,None,None,1)[1] != t.encode("ascii"): raise ValueError("DPAPI failed")
    OUT.parent.mkdir(exist_ok=True)
    # Exclusive creation: cannot overwrite manually provisioned keys.
    with OUT.open("xb") as f: f.write(b)

def publish(st, image=b""):
    global status, png
    with lock: status,png=st,image

def qr_bytes(c, raw):
    from PIL import Image
    if not safe_url(raw,QR_HOSTS): raise ValueError("Unexpected QR host")
    with c._http.stream("GET",raw) as r:
        r.raise_for_status()
        chunks=bytearray()
        for b in r.iter_bytes():
            chunks.extend(b)
            if len(chunks)>200000: raise ValueError("Oversized QR")
    with Image.open(io.BytesIO(chunks)) as im:
        if not (64<=im.width<=1024 and 64<=im.height<=1024): raise ValueError("Invalid QR")
        out=io.BytesIO(); im.convert("RGB").save(out,format="PNG"); return out.getvalue()

def run():
    c = None
    try:
        c=load_client()
        d=c.request_qr_session()
        if not safe_url(d.get("loginUrl",""), QR_HOSTS) or not safe_url(d.get("lp",""), LP_HOSTS):
            raise ValueError("Unapproved QR addresses")
        image=qr_bytes(c,d["qr"])
        publish("scan",image)
        c.wait_for_qr_confirmation(d["lp"],timeout=180)
        publish("select")
        # Account listing is transient. No query is ever addressed to another device.
        t=select_token(c._miot_post("/home/device_list",{"getVirtualModel":False,"getHuamiDevices":0}))
        seal(t)
        publish("saved")
    except FileExistsError: publish("exists")
    except ExactDeviceError: publish("notfound")
    except FormatError: publish("format")
    except Exception: publish("error")  # upstream exceptions can contain login URLs. Do not echo.
    finally:
        if c is not None:
            c._http.cookies.clear(); c._service_token=c._ssecurity=c._user_id=""; c.close()

TEXT = {"ready":"等你准备好后再生成二维码。","prepare":"正在向小米请求二维码，请稍等。","scan":"请用绑定充电器的米家 App 扫码，并在手机核对小米登录授权。二维码限时有效。","select":"已确认，正在匹配这一台充电器。","saved":"已取得此充电器的设备凭证，并使用本机 Windows 当前用户加密保存。尚未连接 BLE。","exists":"本机已有加密凭证，未覆盖。","notfound":"账号中国大陆区没有找到与广播型号和地址均匹配的唯一设备，未保存。","format":"此设备没有返回符合 StandardAuth 格式的凭证；未使用其他密钥代替。","error":"小米登录未完成（可能超时、取消、网络问题或接口变化）；没有保存密钥。可重试。"}
class Page(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def reply(self,code,typ,body):
        self.send_response(code)
        for k,v in {"Content-Type":typ,"Content-Length":str(len(body)),"Cache-Control":"no-store, max-age=0","Content-Security-Policy":"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'","X-Content-Type-Options":"nosniff","Referrer-Policy":"same-origin","X-Frame-Options":"DENY"}.items(): self.send_header(k,v)
        self.end_headers()
        try: self.wfile.write(body)
        except (OSError,ConnectionError): pass
    def local(self):
        return self.client_address[0]==HOST and self.headers.get("Host")==f"{HOST}:{PORT}"
    def do_GET(self):
        if not self.local(): return self.reply(403,"text/plain",b"Forbidden")
        with lock: st, im = ("exists" if status=="ready" and OUT.exists() else status),png
        if self.path=="/status": return self.reply(200,"application/json",json.dumps({"status":st,"source":"kutaike-single-device","ble":False}).encode())
        if self.path=="/qr.png" and st=="scan" and im: return self.reply(200,"image/png",im)
        if self.path!="/": return self.reply(404,"text/plain",b"Not found")
        refresh = '<meta http-equiv="refresh" content="4">' if st in ("prepare","scan","select") else ''
        pic='<img src="/qr.png" alt="小米官方登录二维码">' if st=="scan" else ''
        button = f'<form method="post" action="/start"><input name="csrf" type="hidden" value="{CSRF}"><button>生成小米登录二维码</button></form>' if st in ("ready","error","notfound","format") else ''
        page = f'<!doctype html><html lang="zh-CN"><meta charset="utf-8">{refresh}<meta name="viewport" content="width=device-width,initial-scale=1"><title>酷态科 · 小米扫码</title><style>body{{font:18px/1.65 system-ui;background:#101b28;color:#f1f6ff;max-width:610px;margin:7vh auto;padding:20px}}h1{{font-size:1.5em}}small{{color:#c4d8eb}}button{{padding:12px 20px;font-size:16px;border:0;border-radius:10px}}img{{width:280px;max-width:90%;image-rendering:pixelated}}</style><h1>酷态科 10 号 Ultra · 本机授权</h1><p>{html.escape(TEXT[st])}</p>{pic}{button}<small>只匹配绑定账号中的目标 AD1204U；不要求输入密码，不保存账号会话，不向任何充电器发指令。本机页面不能从手机直接打开，请用手机扫电脑屏幕。</small></html>'
        return self.reply(200,"text/html; charset=utf-8",page.encode())
    def do_POST(self):
        global status,last_action
        if not self.local() or self.headers.get("Origin")!=ORIGIN or self.path!="/start": return self.reply(403,"text/plain",b"Forbidden")
        try: n=int(self.headers.get("Content-Length","0"))
        except ValueError: n=0
        if not 0<n<=160: return self.reply(400,"text/plain",b"Bad request")
        token=parse_qs(self.rfile.read(n).decode("ascii", errors="ignore")).get("csrf",[""])[0]
        if not hmac.compare_digest(token,CSRF): return self.reply(403,"text/plain",b"Forbidden")
        with lock:
            if not OUT.exists() and status in ("ready","error","notfound","format"):
                status="prepare"; last_action=time.monotonic(); threading.Thread(target=run,daemon=True).start()
        self.send_response(303);self.send_header("Location","/");self.send_header("Cache-Control","no-store");self.end_headers()

def serve():
    server=ThreadingHTTPServer((HOST,PORT),Page)
    server.timeout=1
    while time.monotonic()-last_action<3600:
        server.handle_request()
    server.server_close()
if __name__=="__main__":
    require_target(MAC)
    serve()
