"""Real-Chromium, isolated-profile click regression; fake QR action: no Xiaomi traffic or BLE."""
import json, os, subprocess, tempfile, threading, time
from pathlib import Path
import httpx, websocket
import xiaomi_qr_local as app

def run_test():
    rows = []
    class Capture(app.Page):
        def send_response(self, code, message=None):
            if self.command == "POST":
                rows.append((code,self.headers.get("Origin","-"),self.headers.get("Sec-Fetch-Site","-")))
            print("fixture HTTP:", self.command, self.path.split("?")[0],code,flush=True)
            super().send_response(code,message)
    app.run=lambda: app.publish("error")
    server=app.ThreadingHTTPServer((app.HOST,0), Capture)
    app.PORT=server.server_address[1]
    app.ORIGIN=f"http://{app.HOST}:{app.PORT}"
    threading.Thread(target=server.serve_forever,daemon=True).start()
    chrome=Path(os.environ["ProgramFiles"])/"Google"/"Chrome"/"Application"/"chrome.exe"
    (app.ROOT/"runtime").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=app.ROOT/"runtime",prefix="qr-ui-test-",ignore_cleanup_errors=True) as tmp:
        app.OUT=Path(tmp)/"unused.dpapi"
        proc=subprocess.Popen([str(chrome),"--headless=new","--disable-gpu","--disable-extensions","--no-first-run","--no-default-browser-check","--disable-background-networking","--disable-component-update","--disable-sync","--no-proxy-server","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",f"--user-data-dir={tmp}","--remote-debugging-address=127.0.0.1","--remote-debugging-port=0","about:blank"],creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        ws=None
        try:
            end=time.monotonic()+12
            f=Path(tmp)/"DevToolsActivePort"
            while not f.is_file() and time.monotonic()<end: time.sleep(.1)
            port=int(f.read_text().splitlines()[0])
            client=httpx.Client(trust_env=False)
            targets=client.get(f"http://127.0.0.1:{port}/json/list").json()
            target=next(i for i in targets if i["type"]=="page")
            ws=websocket.create_connection(target["webSocketDebuggerUrl"],suppress_origin=True,timeout=5)
            counter=0
            def cdp(method,params):
                nonlocal counter
                counter+=1
                ws.send(json.dumps({"id":counter,"method":method,"params":params}))
                while True:
                    msg=json.loads(ws.recv())
                    if msg.get("id")==counter: return msg["result"]
            print("nav:",cdp("Page.navigate",{"url": app.ORIGIN+"/"}).get("errorText"),flush=True)
            for _ in range(50):
                result=cdp("Runtime.evaluate",{"expression":"!!document.querySelector('form button')","returnByValue":True})
                if result.get("result",{}).get("value"): break
                time.sleep(.1)
            print("preclick:",cdp("Runtime.evaluate",{"expression":"document.title + ' hasButton=' + !!document.querySelector('button')","returnByValue":True})["result"].get("value"),flush=True)
            cdp("Runtime.evaluate",{"expression":"document.querySelector('form button').click()","userGesture":True})
            for _ in range(40):
                if rows: break
                time.sleep(.1)
            if not rows: raise RuntimeError("No POST observed")
            for code,origin,site in rows:
                print("Chromium form result:",code,"Origin:",origin,"Fetch-Site:",site)
            return rows[0][0]
        finally:
            if ws:
                try: ws.send(json.dumps({"id":9000,"method":"Browser.close"}));ws.close(timeout=1)
                except Exception: pass
            try: proc.wait(timeout=4)
            except subprocess.TimeoutExpired: proc.terminate();proc.wait(timeout=5)
            server.shutdown();server.server_close()
if __name__=="__main__":
    print("fake endpoint, no login / no BLE")
    assert run_test() == 303
