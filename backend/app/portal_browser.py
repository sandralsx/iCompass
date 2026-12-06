"""Ephemeral, workspace-scoped browser sessions. No school cookies are persisted."""

import asyncio
import base64
import hashlib
import ipaddress
import json
import select
import socket
import socketserver
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from .workflow_web import validate_url


def public_target(host, port):
    validate_url(f'https://{host}:{port}')
    addresses = list(
        dict.fromkeys(
            item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        )
    )
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError('学校链接不能访问本机或私有网络。')
    return addresses[0], port


class PublicProxy(socketserver.StreamRequestHandler):
    """Pin each connection to a validated public IP, including HTTPS tunnels."""

    def handle(self):
        upstream = None
        try:
            method, target, protocol = (
                self.rfile.readline(8192).decode('latin1').strip().split(' ', 2)
            )
            headers = []
            for _ in range(100):
                line = self.rfile.readline(16384)
                if line in (b'\r\n', b'\n', b''):
                    break
                headers.append(line)
            if method == 'CONNECT':
                host, port = target.rsplit(':', 1)
                address = public_target(host.strip('[]'), int(port))
            else:
                parsed = validate_url(target)
                address = public_target(parsed.hostname, parsed.port or 80)
            upstream = socket.create_connection(address, timeout=8)
            if method == 'CONNECT':
                self.wfile.write(b'HTTP/1.1 200 Connection established\r\n\r\n')
                self.wfile.flush()
            else:
                path = parsed.path or '/'
                if parsed.query:
                    path += '?' + parsed.query
                upstream.sendall(
                    f'{method} {path} {protocol}\r\n'.encode('latin1') + b''.join(headers) + b'\r\n'
                )
            # rbufsize=0 keeps HTTP request bodies available to the tunnel.
            for stream in (self.connection, upstream):
                stream.settimeout(15)
            while True:
                ready, _, _ = select.select([self.connection, upstream], [], [], 30)
                if not ready:
                    break
                for source in ready:
                    chunk = source.recv(65536)
                    if not chunk:
                        return
                    (upstream if source is self.connection else self.connection).sendall(chunk)
        except Exception:
            try:
                self.wfile.write(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
            except OSError:
                pass
        finally:
            if upstream:
                upstream.close()

    rbufsize = 0


class ProxyServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


FIELD_SELECTOR = 'input,textarea,select'
READ_FIELDS = r"""els => els.map((e,index)=>{
 const label=Array.from(e.labels||[]).map(l=>l.innerText).join(' ')||e.getAttribute('aria-label')||e.placeholder||e.name||e.id;
 const type=(e.type||e.tagName).toLowerCase();
 const visible=!!e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
 const protectedField=/password|hidden|submit|button|reset|file|checkbox|radio/.test(type)||/password|credit.?card|card.?number|cc[-_]|cvv|cvc|iban|routing|account.?number|ssn|social.security|passport|national.?id|tax.?id|signature|captcha|verification.code|one.time.code|\botp\b|birth.?date|date.of.birth|密码|护照|签名|验证码|银行卡|身份证|出生日期/i.test(label+' '+e.name+' '+e.autocomplete);
 return {id:String(index),label:label.slice(0,220),type,required:e.required,disabled:e.disabled||e.readOnly,
 visible,protected:protectedField,value:protectedField?'':e.value.slice(0,15000),
 options:e.tagName==='SELECT'?Array.from(e.options).slice(0,250).map(o=>({value:o.value,label:o.text,disabled:o.disabled})):[]};
}).filter(f=>f.visible&&!f.disabled&&!f.protected).slice(0,100)"""


class PortalBrowsers:
    def __init__(self):
        # Sync Playwright objects never leave their owning thread (also works on Windows).
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='portal-browser')
        self.sessions = {}
        self.playwright = self.browser = self.proxy = None
        self.lifespans = 0
        self.pool_closed = False

    def enter(self):
        if self.pool_closed:
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='portal-browser')
            self.pool_closed = False
        self.lifespans += 1

    async def leave(self):
        self.lifespans -= 1
        if self.lifespans == 0:
            await self.call('shutdown')
            self.executor.shutdown(wait=False)
            self.pool_closed = True

    async def call(self, method, *args):
        # A native JavaScript dialog pauses the browser command. Resolve it on
        # an independent HTTP request, without queueing behind that command.
        if method in {'frame', 'interact', 'close'} and len(args) >= 2:
            owner, sid = args[:2]
            entry = self.sessions.get(sid)
            if entry and entry['owner'] == owner and entry.get('dialog_state'):
                entry['touched'] = time.monotonic()
                if method == 'frame':
                    return {**entry['last_frame'], 'dialog': entry['dialog_state']}
                action = args[2] if method == 'interact' else {}
                if method == 'close' or action.get('kind') == 'dialog':
                    entry['dialog_accept'] = method != 'close' and bool(action.get('accept'))
                    entry['dialog_signal'].set()
                    if method == 'interact':
                        return None
        return await asyncio.get_running_loop().run_in_executor(
            self.executor, lambda: getattr(self, method)(*args)
        )

    def start(self):
        if self.browser and self.browser.is_connected():
            return
        from playwright.sync_api import sync_playwright

        self.proxy = ProxyServer(('127.0.0.1', 0), PublicProxy)
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.playwright = sync_playwright().start()
        try:
            self.browser = self.playwright.chromium.launch(
                headless=True,
                proxy={
                    'server': f'http://127.0.0.1:{self.proxy.server_address[1]}',
                    'bypass': '<-loopback>',
                },
                args=[
                    '--disable-quic',
                    '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                ],
            )
        except Exception:
            self.shutdown()
            raise ValueError(
                '网申浏览器尚未安装，请运行 backend/.venv/Scripts/python -m playwright install chromium。'
            )

    def owned(self, owner, sid):
        entry = self.sessions.get(sid)
        if not entry or entry['owner'] != owner:
            raise ValueError('浏览器会话已结束，请重新打开学校页面。')
        if time.monotonic() - entry['touched'] > 1800:
            self.close(owner, sid)
            raise ValueError('浏览器闲置超过 30 分钟，请重新打开。')
        entry['touched'] = time.monotonic()
        if entry['page'].is_closed():
            pages = entry['context'].pages
            if not pages:
                raise ValueError('学校页面已关闭，请重新打开。')
            entry['page'] = pages[-1]
        return entry

    def open(self, owner, application_id, url):
        validate_url(url)
        self.start()
        for sid, entry in list(self.sessions.items()):
            if entry['owner'] == owner or time.monotonic() - entry['touched'] > 1800:
                self.close(entry['owner'], sid)
        if len(self.sessions) >= 4:
            raise ValueError('网申浏览器正在使用中，请稍后重试。')
        context = self.browser.new_context(
            viewport={'width': 1200, 'height': 800}, accept_downloads=False, service_workers='block'
        )

        def network(route):
            try:
                validate_url(route.request.url)
                route.fallback()
            except Exception:
                route.abort()

        context.route('**/*', network)
        context.route_web_socket('**/*', lambda ws: ws.close())
        sid = uuid.uuid4().hex
        entry = {
            'owner': owner,
            'application_id': application_id,
            'context': context,
            'page': context.new_page(),
            'touched': time.monotonic(),
            'plans': {},
            'chooser': None,
            'dialog': None,
        }
        self.sessions[sid] = entry

        def bind(page):
            entry['page'] = page
            page.set_default_timeout(5000)
            page.on('filechooser', lambda chooser: entry.update(chooser=chooser))

            def dialog_opened(dialog):
                if not entry.get('last_frame'):
                    dialog.dismiss()
                    return
                entry['dialog_accept'] = False
                entry['dialog_signal'] = threading.Event()
                entry['dialog_state'] = {'type': dialog.type, 'message': dialog.message[:1000]}
                try:
                    entry['dialog_signal'].wait(45)
                    if entry['dialog_accept'] and dialog.type != 'prompt':
                        dialog.accept()
                    else:
                        dialog.dismiss()
                finally:
                    entry['dialog_state'] = None

            page.on('dialog', dialog_opened)

        bind(entry['page'])
        context.on('page', bind)
        try:
            entry['page'].goto(url, wait_until='domcontentloaded', timeout=40000)
            return self.frame(owner, sid)
        except Exception:
            self.close(owner, sid)
            raise ValueError('学校页面暂时无法打开，请检查门户地址后重试。')

    def frame(self, owner, sid):
        entry = self.owned(owner, sid)
        page = entry['page']
        dialog = (
            {'type': entry['dialog'].type, 'message': entry['dialog'].message[:1000]}
            if entry['dialog']
            else None
        )
        if dialog and entry.get('last_frame'):
            return {**entry['last_frame'], 'dialog': dialog}
        result = {
            'id': sid,
            'application_id': entry['application_id'],
            'url': page.url,
            'title': page.title(),
            'image': base64.b64encode(
                page.screenshot(type='jpeg', quality=65, timeout=8000)
            ).decode(),
            'width': 1200,
            'height': 800,
            'file_chooser': bool(entry['chooser']),
            'dialog': dialog,
        }
        entry['last_frame'] = result
        return result

    def interact(self, owner, sid, action):
        entry = self.owned(owner, sid)
        page = entry['page']
        kind = action['kind']
        if kind == 'click':
            page.mouse.click(action['x'], action['y'])
        elif kind == 'scroll':
            page.mouse.wheel(0, action['delta'])
        elif kind == 'text':
            page.keyboard.insert_text(action['text'])
        elif kind == 'key':
            page.keyboard.press(action['key'])
        elif kind == 'back':
            page.go_back(wait_until='domcontentloaded', timeout=25000)
        elif kind == 'reload':
            page.reload(wait_until='domcontentloaded', timeout=25000)
        elif kind == 'dialog' and entry['dialog']:
            if action.get('accept'):
                entry['dialog'].accept()
            else:
                entry['dialog'].dismiss()
            entry['dialog'] = None
        entry['plans'].clear()

    def inspect(self, owner, sid):
        entry = self.owned(owner, sid)
        page = entry['page']
        fields = []
        for index, frame in enumerate(page.frames[:20]):
            try:
                for field in frame.locator(FIELD_SELECTOR).evaluate_all(READ_FIELDS):
                    field.update(frame=index, frame_url=frame.url, id=f'{index}:{field["id"]}')
                    fields.append(field)
            except Exception:
                continue
        content = {'url': page.url, 'fields': fields[:100]}
        signature = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
        entry['snapshot'] = content
        entry['signature'] = signature
        return {**content, 'signature': signature, 'title': page.title()}

    def store_plan(self, owner, sid, signature, plan, context_signature):
        entry = self.owned(owner, sid)
        if self.inspect(owner, sid)['signature'] != signature:
            raise ValueError('页面已变化，请重新分析当前页。')
        pid = uuid.uuid4().hex
        entry['plans'] = {
            pid: {'signature': signature, 'plan': plan, 'context_signature': context_signature}
        }
        return pid

    def apply(self, owner, sid, pid, selected, context_signature):
        entry = self.owned(owner, sid)
        saved = entry['plans'].pop(pid, None)
        if not saved:
            raise ValueError('填写建议已失效，请重新分析当前页。')
        if saved['context_signature'] != context_signature:
            raise ValueError('个人资料或文书已更新，请重新分析当前页。')
        snapshot = self.inspect(owner, sid)
        if snapshot['signature'] != saved['signature']:
            raise ValueError('页面或已填内容有变化，请重新分析后再确认。')
        proposals = {p['field_id']: p for p in saved['plan']['proposals']}
        if (
            not selected
            or len(selected) != len(set(selected))
            or any(i not in proposals for i in selected)
        ):
            raise ValueError('请选择有效的填写建议。')
        fields = {f['id']: f for f in snapshot['fields']}
        completed = []
        failed = []
        for fid in selected:
            proposal = proposals[fid]
            field = fields[fid]
            try:
                frame, index = map(int, fid.split(':'))
                live_fields = self.inspect(owner, sid)['fields']
                live = next((f for f in live_fields if f['id'] == fid), None)
                if not live or any(
                    live[k] != field[k] for k in ('label', 'type', 'frame_url', 'value', 'options')
                ):
                    raise ValueError('Field changed')
                locator = entry['page'].frames[frame].locator(FIELD_SELECTOR).nth(index)
                if field['type'] in {'select-one', 'select-multiple'}:
                    locator.select_option(proposal['value'])
                else:
                    locator.fill(proposal['value'])
                completed.append(field['label'])
            except Exception:
                failed.append(field['label'])
                break  # A dynamic page may have removed/reordered later fields.
        return {
            'filled': completed,
            'failed': failed,
            'remaining': len(selected) - len(completed) - len(failed),
        }

    def upload(self, owner, sid, name, content, mime):
        entry = self.owned(owner, sid)
        if not entry['chooser']:
            raise ValueError('请先点击学校页面里的文件上传按钮。')
        entry['chooser'].set_files({'name': name, 'mimeType': mime, 'buffer': content})
        entry['chooser'] = None
        entry['plans'].clear()

    def close(self, owner, sid):
        entry = self.sessions.get(sid)
        if entry and entry['owner'] == owner:
            self.sessions.pop(sid)
            entry['context'].close()

    def shutdown(self):
        for entry in list(self.sessions.values()):
            try:
                entry['context'].close()
            except Exception:
                pass
        self.sessions.clear()
        if self.browser:
            try:
                self.browser.close()
            except Exception:
                pass
        if self.playwright:
            try:
                self.playwright.stop()
            except Exception:
                pass
        if self.proxy:
            self.proxy.shutdown()
            self.proxy.server_close()
        self.browser = self.playwright = self.proxy = None

    def reap(self):
        for sid, entry in list(self.sessions.items()):
            if time.monotonic() - entry['touched'] > 1800:
                self.close(entry['owner'], sid)
