"""Ephemeral loopback setup UI. No secrets in URLs, responses or HTTP logs."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import secrets
from .core import encoded, RECIPIENT, digest

PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Pw-Ai Usage Monitor · 本机配置</title>
<style>body{font:15px/1.65 system-ui;background:#f3f5f7;color:#1c2b3a;margin:0}main{max-width:980px;margin:32px auto;padding:0 24px}h1{font-size:26px;margin:0}h2{font-size:18px}section{background:white;border:1px solid #dce2e8;border-radius:10px;padding:20px;margin:18px 0}label{display:block;margin:10px 0}input,select,textarea,button{font:inherit;border:1px solid #bcc7d1;border-radius:6px;padding:8px;box-sizing:border-box}input,textarea{width:100%}textarea{min-height:95px}button{background:#185b82;color:white;cursor:pointer;margin:8px 8px 0 0}button.secondary{background:white;color:#185b82}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef2f6;padding:16px;border-radius:6px;font-size:13px}small{color:#516578}.row{display:grid;grid-template-columns:1fr 1fr;gap:18px}#notice{position:sticky;top:0;background:#e8f2f7;padding:12px;border-bottom:1px solid #aac2d0;display:none}@media(max-width:620px){.row{grid-template-columns:1fr}}</style>
<div id="notice" role="status"></div><main><h1>Pw-Ai Usage Monitor</h1><p>本机配置 · 固定汇集邮箱 <b>joxupw@gmail.com</b> · 北京时间 <b>09:00 / 16:30</b></p>
<section><h2>1　初始化本机</h2><div class="row"><label>设备名称<input id="name" placeholder="例如：研发 Mac"></label><label>角色<select id="role"><option value="collector">采集电脑</option><option value="hub">汇集主机</option></select></label></div><button onclick="init()">初始化</button><button class="secondary" onclick="refresh()">刷新状态</button><p id="identity"></p></section>
<section><h2>2　设备接入</h2><p>采集电脑先初始化，把设备 ID 与发件邮箱交给汇集主机登记。接入文件只交给对应电脑。</p><div class="row"><div><label>主机登记：采集设备 ID<input id="device"></label><label>该设备发件邮箱<input id="peeremail" type="email"></label><button onclick="enroll()">生成私有接入文件</button></div><div><label>采集端：选择接入文件<input id="enrollment" type="file" accept="application/json,.json"></label><button onclick="importPair()">导入接入文件</button></div></div></section>
<section><h2>3　本机邮箱授权</h2><p>汇集主机使用 joxupw@gmail.com；采集端使用登记的发件邮箱。应用专用密码仅存本机系统凭据库。</p><label>本机邮箱<input id="address" type="email" autocomplete="username"></label><div class="row"><label>SMTP SSL 服务器<input id="smtp" value="smtp.gmail.com"></label><label>IMAP SSL 服务器<input id="imap" value="imap.gmail.com"></label></div><label>应用专用密码<input id="password" type="password" autocomplete="off"></label><button onclick="mailConfig()">保存授权并自动测试</button><p><small>首版采用 SMTP 465、IMAP 993。Google 应用专用密码需要两步验证。主机保存后检查收件；采集端保存后自动发送注册测试。</small></p></section>
<section><h2>4　选择采集来源</h2><p>只读取你登记的路径；不扫描全盘，不发送完整对话。</p><div class="row"><label>工具<select id="tool"><option value="codex">Codex</option><option value="claude">Claude Code</option><option value="antigravity">Antigravity（工作日志，Token待验证）</option></select></label><label>项目名称<input id="project" value="待归类"></label></div><label>日志路径<input id="source" placeholder="例如：~/.codex/sessions 或 ~/.claude/projects"></label><button onclick="sourceAdd()">登记来源</button><button class="secondary" onclick="call('collect',{})">检查采集</button></section>
<section><h2>5　安装 Skill 与后台任务</h2><p>先预览所选工具的用户级配置差异，确认后安装；不覆盖项目规则。重新打开工具后验证自动落日志。</p><label><input id="rules" type="checkbox" style="width:auto" checked> 同时启用用户级自动记录规则</label><button onclick="integration(false)">预览 Skill 配置差异</button><button class="secondary" onclick="integration(true)">应用已预览的配置</button><button onclick="call('install-scheduler',{})">启用登录后后台任务</button><button class="secondary" onclick="call('remove-scheduler',{})">停用后台任务</button></section>
<section><h2>运行与校验</h2><button onclick="call('tick',{})">执行一次完整检查</button><button class="secondary" onclick="call('send-now',{})">立即发送待同步记录</button><pre id="output">等待初始化或读取状态。</pre></section></main>
<script>
const token=location.hash.slice(1);history.replaceState(null,'',location.pathname);const $=id=>document.getElementById(id);let preview=null;
async function request(action,data={}){const r=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Setup-Token':token},body:JSON.stringify(data)});const v=await r.json();if(!r.ok)throw Error(v.error||'请求失败');return v}
async function call(action,data={}){try{const v=await request(action,data);$('output').textContent=JSON.stringify(v,null,2);$('notice').textContent='已完成：'+action;$('notice').style.display='block';return v}catch(e){$('notice').textContent=e.message;$('notice').style.display='block';return null}}
async function refresh(){const s=await call('status');if(s){$('identity').textContent='设备 ID：'+s.config.device_id+'　角色：'+s.config.role;$('address').value=s.mail?.address||(s.config.role==='hub'?'joxupw@gmail.com':'')}}
async function init(){await call('init',{name:$('name').value||'本机',role:$('role').value});await refresh()}
async function enroll(){try{const v=await request('enroll',{device_id:$('device').value,address:$('peeremail').value,name:$('device').value});const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(v)],{type:'application/json'}));a.download='pw-ai-usage-enrollment.json';a.click();URL.revokeObjectURL(a.href);$('output').textContent='私有接入文件已下载；未在页面展示密钥。'}catch(e){$('output').textContent=e.message}}
async function importPair(){const f=$('enrollment').files[0];if(!f)return;try{await call('enroll-import',JSON.parse(await f.text()))}catch(e){$('output').textContent='接入文件格式无效'}}
async function mailConfig(){const password=$('password').value;try{await call('mail-config',{settings:{address:$('address').value,smtp_host:$('smtp').value,smtp_port:465,imap_host:$('imap').value,imap_port:993},password})}finally{$('password').value=''}}
async function sourceAdd(){await call('source-add',{tool:$('tool').value,path:$('source').value,project:$('project').value})}
async function integration(apply){const key=JSON.stringify({tool:$('tool').value,with_rules:$('rules').checked});if(apply&&preview!==key){$('output').textContent='请先预览当前工具与规则设置的差异。';return}const v=await call('integrate',{tool:$('tool').value,with_rules:$('rules').checked,apply});if(v&&!apply)preview=key}
refresh();</script></html>'''

def make_server(store, vault, port=18851):
    token = secrets.token_urlsafe(32)
    previews = {}
    def collection_store():
        if store.config()["role"] != "hub": return store, vault
        from .host import local_collector
        return local_collector(store, vault)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def reply(self, status, body, content_type="application/json; charset=utf-8"):
            raw = body.encode() if isinstance(body, str) else encoded(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers(); self.wfile.write(raw)
        def do_GET(self):
            if self.path != "/": return self.reply(404, {"error": "未找到"})
            return self.reply(200, PAGE, "text/html; charset=utf-8")
        def do_POST(self):
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host or not hmac.compare_digest(self.headers.get("X-Setup-Token", ""), token):
                return self.reply(403, {"error": "本机配置授权不符"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 262144 or self.headers.get("Content-Type") != "application/json": raise ValueError("请求大小或类型无效")
                data = json.loads(self.rfile.read(length)); action = self.path.removeprefix("/api/")
                from . import runtime, transport, collectors, scheduler, integration
                if action == "init": result = store.init(data["name"], data["role"])
                elif action == "status": result = runtime.status(store)
                elif action == "enroll": result = transport.enroll(store, vault, data["device_id"], data["address"], data["name"])
                elif action == "enroll-import": transport.import_enrollment(store, vault, data); result = {"paired": True}
                elif action == "mail-config":
                    transport.configure_mail(store, vault, data["settings"], data["password"])
                    selected, selected_vault = collection_store()
                    if selected.root != store.root:
                        transport.configure_mail(selected, selected_vault, data["settings"], data["password"])
                    result = {"configured": True, "collector_test": runtime.tick(selected, selected_vault)}
                    if selected.root != store.root: result["receiver_test"] = runtime.tick(store, vault)
                elif action == "source-add": result = collectors.add_source(collection_store()[0], data["tool"], data["path"], data.get("project", "待归类"))
                elif action == "collect": result = collectors.collect(collection_store()[0])
                elif action == "tick":
                    selected, selected_vault = collection_store()
                    result = {"collector": runtime.tick(selected, selected_vault)}
                    if selected.root != store.root: result["receiver"] = runtime.tick(store, vault)
                elif action == "send-now":
                    selected, selected_vault = collection_store()
                    result = {"queued": transport.queue_incremental(selected, selected_vault, True), "sent": transport.send_pending(selected, selected_vault)}
                elif action == "install-scheduler":
                    selected = collection_store()[0]
                    result = {"collector": scheduler.install(selected)}
                    if selected.root != store.root: result["receiver"] = scheduler.install(store)
                elif action == "remove-scheduler":
                    result = {"receiver": scheduler.remove(store)}
                    from .core import Store
                    if (store.root / "local-collector/monitor.sqlite3").exists(): result["collector"] = scheduler.remove(Store(store.root / "local-collector"))
                elif action == "integrate":
                    selected = collection_store()[0]
                    key = (data["tool"], bool(data.get("with_rules")))
                    result = integration.integrate(selected, key[0], False, key[1])
                    fingerprint = digest(result["changes"])
                    if data.get("apply"):
                        if previews.get(key) != fingerprint: raise ValueError("配置未预览或已变化，请重新预览后应用")
                        result = integration.integrate(selected, key[0], True, key[1])
                        previews.pop(key, None)
                    else: previews[key] = fingerprint
                else: return self.reply(404, {"error": "不支持的动作"})
                self.reply(200, result)
            except (ValueError, KeyError, TypeError) as exc:
                from .core import scrub
                self.reply(422, {"error": scrub(str(exc))[:300]})
            except Exception:
                self.reply(500, {"error": "本机操作未完成，请检查系统权限、依赖和邮箱授权"})
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server, token

def serve(store, vault, port, open_browser=False):
    server, token = make_server(store, vault, port)
    print(f"本机配置入口：http://127.0.0.1:{server.server_port}/#{token}", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/#{token}")
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
