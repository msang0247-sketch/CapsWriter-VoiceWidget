# -*- coding: utf-8 -*-
"""
语音小浮窗 · 终末地风格（小巧常驻，置顶在屏幕边上）

  · 只有一个黄色八边形麦克风小圆钮，无边框、不占任务栏、始终置顶
  · 点一下麦克风开始录音，说完再点一下手动结束 → 识别 → 自动粘贴回刚才的窗口（如 ChatGPT）
  · 按住拖动可随便挪位置（记住上次位置）；右键有菜单：置顶 / 自动粘贴 / 复制上次结果 / 退出

单独运行：  D:\\ai\\python312\\pythonw.exe -X utf8 语音小浮窗.py
测试用：    python.exe -X utf8 语音小浮窗.py --test-file 某音频.mp3 [--test-delay 4]
"""
import base64
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

try:  # 让窗口按物理像素渲染，PIL 绘制的小部件才够锐利
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER_EXE = os.path.join(ROOT, 'start_server.exe')
HOT_FILE = os.path.join(ROOT, 'hot.txt')
POS_FILE = os.path.join(ROOT, 'widget_pos.json')
PORT = 6016

import tkinter as tk  # noqa: E402

import sounddevice as sd  # noqa: E402

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

# ---------------- 配色（终末地） ----------------
KEY = '#010203'          # 透明色键（这些像素透明且可点穿）
YELLOW = '#FFE600'
YELLOW_DIM = '#B8A600'
WHITE = '#F2F1EA'
GRAY = '#8E9188'
DIM = '#5C6057'
RED = '#FF4B3A'
DARK = '#14160f'
DARK2 = '#24271e'
LINE = '#3b3e32'

CN = 'Microsoft YaHei UI'
COND = 'Bahnschrift'

SR = 48000
BLOCK = 2400

W, H = 104, 124
CX, CY = 52, 50


# ---------------- 最小 WebSocket 客户端 ----------------
class WS:
    def __init__(self, host='127.0.0.1', port=PORT, timeout=30):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f'GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n'
            f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n'
            f'Sec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n\r\n'
        )
        self.sock.sendall(req.encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError('handshake closed')
            buf += chunk
        head, rest = buf.split(b'\r\n\r\n', 1)
        if b' 101 ' not in head.split(b'\r\n', 1)[0] + b' ':
            raise ConnectionError('handshake failed: %r' % head[:80])
        self.buf = bytearray(rest)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise ConnectionError('socket closed')
            self.buf += chunk
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def send_text(self, text: str):
        payload = text.encode('utf-8')
        n = len(payload)
        header = bytearray([0x81])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack('>H', n)
        else:
            header.append(0x80 | 127)
            header += struct.pack('>Q', n)
        mask = os.urandom(4)
        header += mask
        data = payload
        if n:
            m = np.tile(np.frombuffer(mask, dtype=np.uint8), n // 4 + 1)[:n]
            data = np.bitwise_xor(np.frombuffer(payload, dtype=np.uint8), m).tobytes()
        self.sock.sendall(bytes(header) + data)

    def recv_text(self, timeout=60):
        self.sock.settimeout(timeout)
        parts = []
        while True:
            b1, b2 = self._read(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack('>H', self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack('>Q', self._read(8))[0]
            if b2 & 0x80:
                self._read(4)
            payload = self._read(ln)
            if opcode == 0x9:
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if opcode == 0x8:
                raise ConnectionError('server closed')
            parts.append(payload)
            if fin:
                return b''.join(parts).decode('utf-8')

    def close(self):
        try:
            self.sock.sendall(bytes([0x88, 0x80]) + os.urandom(4))
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def recognize_pcm(pcm16k, timeout=45):
    ws = WS(timeout=10)
    try:
        task_id = str(uuid.uuid4())
        t0 = time.time()
        msg = {
            'task_id': task_id,
            'source': 'mic',
            'data': base64.b64encode(np.ascontiguousarray(pcm16k, dtype=np.float32).tobytes()).decode('ascii'),
            'is_final': True,
            'time_start': t0,
            'seg_duration': 60.0,
            'seg_overlap': 4.0,
            'context': '',
            'language': 'auto',
        }
        ws.send_text(json.dumps(msg, ensure_ascii=False))
        while True:
            d = json.loads(ws.recv_text(timeout))
            if d.get('task_id') == task_id and d.get('is_final'):
                return (d.get('text') or '').strip(), time.time() - t0
    finally:
        ws.close()


def load_hot_rules():
    rules = []
    try:
        with open(HOT_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                parts = [p.strip() for p in line.split('|') if p.strip()]
                if len(parts) < 2:
                    continue
                good = parts[0]
                for alt in parts[1:]:
                    rules.append((alt, good))
    except OSError:
        pass
    rules.sort(key=lambda r: -len(r[0]))
    return rules


HOT_RULES = load_hot_rules()


def apply_hot(text: str) -> str:
    for alt, good in HOT_RULES:
        if not alt:
            continue
        if alt in text or (alt.isascii() and re.search(re.escape(alt), text, re.IGNORECASE)):
            text = re.sub(re.escape(alt), good.replace('\\', r'\\'), text, flags=re.IGNORECASE)
    return text


def pids_of(name):
    if psutil is None:
        return []
    out = []
    for p in psutil.process_iter(['name', 'pid']):
        try:
            if (p.info['name'] or '').lower() == name.lower():
                out.append(p.info['pid'])
        except Exception:
            pass
    return out


def port_listening(port=PORT):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.15)
    try:
        return s.connect_ex(('127.0.0.1', port)) == 0
    except Exception:
        return False
    finally:
        s.close()


TRANSIENT_CLASSES = ('Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'Progman', 'WorkerW',
                     'Windows.UI.Core.CoreWindow', 'SysShadow', 'ForegroundStaging',
                     'ConsoleWindowClass', 'CASCADIA_HOSTING_WINDOW_CLASS', 'PseudoConsoleWindow')


def is_transient(hwnd):
    """系统/终端等瞬态窗口不作为“刚才的窗口”记录。"""
    try:
        u = ctypes.windll.user32
        buf = ctypes.create_unicode_buffer(128)
        u.GetClassNameW(hwnd, buf, 128)
        return buf.value in TRANSIENT_CLASSES
    except Exception:
        return True


def _dbg(msg):
    if os.environ.get('BALL_DEBUG'):
        try:
            with open(os.path.join(os.environ.get('TEMP', '.'), 'ball_debug.log'), 'a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S ') + str(msg) + '\n')
        except Exception:
            pass


from PIL import ImageTk  # noqa: E402

W, H = 104, 124            # 设计稿尺寸（逻辑像素），实际按 DPI 缩放
CX, CY = 52, 53
DESIGN_W, DESIGN_H = W, H


def octagon(cx, cy, r, rot=math.pi / 8):
    return [(cx + r * math.cos(rot + k * math.pi / 4), cy + r * math.sin(rot + k * math.pi / 4))
            for k in range(8)]


def _font_pil(px_size, bold=False):
    fonts_dir = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
    names = ['bahnschrift.ttf'] if bold else ['consola.ttf', 'cour.ttf']
    for n in names:
        try:
            return ImageFont.truetype(os.path.join(fonts_dir, n), max(6, int(round(px_size))))
        except Exception:
            continue
    return ImageFont.load_default()


def render_widget(state, S, O=3):
    """用 PIL 超采样绘制浮窗底图（卡片层次 / 渐变 / 发光 / 浮雕八边形 / 刻度表盘）。

    state: 'idle' | 'listening' | 'recognizing'；S: 物理像素缩放（1.0 / 1.25 / 1.5 ...）
    返回物理像素尺寸的 RGBA 图。
    """
    px_w, px_h = max(1, round(DESIGN_W * S)), max(1, round(DESIGN_H * S))
    k = S * O
    Nw, Nh = px_w * O, px_h * O

    def F(v):
        return v * k

    img = Image.new('RGBA', (Nw, Nh), (0, 0, 0, 0))

    # ---- 卡片：圆角 + 纵向深色渐变 ----
    cx0, cy0, cx1, cy1, crad = 3, 3, 101, 121, 15
    cmask = Image.new('L', (Nw, Nh), 0)
    ImageDraw.Draw(cmask).rounded_rectangle(
        [F(cx0), F(cy0), F(cx1), F(cy1)], radius=F(crad), fill=255)
    strip = Image.new('RGB', (1, 256))
    for i in range(256):
        t = i / 255.0
        strip.putpixel((0, i), (round(33 + (10 - 33) * t),
                                round(37 + (12 - 37) * t),
                                round(26 + (7 - 26) * t)))
    img.paste(strip.resize((Nw, Nh)).convert('RGBA'), (0, 0), cmask)

    # 左上角环境暖光（极低透明度，制造体积感）
    amb = Image.new('RGBA', (Nw, Nh), (0, 0, 0, 0))
    ImageDraw.Draw(amb).ellipse([F(-18), F(-34), F(86), F(52)], fill=(255, 230, 0, 20))
    amb = amb.filter(ImageFilter.GaussianBlur(F(16)))
    amb.putalpha(ImageChops.multiply(amb.getchannel('A'), cmask))
    img = Image.alpha_composite(img, amb)
    d = ImageDraw.Draw(img)

    # 卡片描边 + 顶部受光高光
    d.rounded_rectangle([F(cx0), F(cy0), F(cx1), F(cy1)], radius=F(crad),
                        outline=(74, 78, 60, 255), width=max(1, round(F(0.9))))
    d.line([(F(cx0 + crad), F(cy0 + 1.1)), (F(cx1 - crad), F(cy0 + 1.1))],
           fill=(255, 255, 255, 20), width=max(1, round(F(0.8))))
    d.line([(F(cx0 + crad), F(cy1 - 1.1)), (F(cx1 - crad), F(cy1 - 1.1))],
           fill=(0, 0, 0, 70), width=max(1, round(F(0.8))))

    # 工业风角标（左上亮黄 / 右下暗灰）
    bx, by, bl = 10.5, 10.5, 8.5
    d.line([(F(bx), F(by + bl)), (F(bx), F(by)), (F(bx + bl), F(by))],
           fill=(255, 230, 0, 235), width=max(1, round(F(1.6))), joint='curve')
    ex, ey, el = 93.5, 113.5, 7.0
    d.line([(F(ex), F(ey - el)), (F(ex), F(ey)), (F(ex - el), F(ey))],
           fill=(104, 108, 86, 200), width=max(1, round(F(1.2))), joint='curve')

    # 顶部微字 + 状态小方块
    f_micro = _font_pil(F(6.2))
    d.text((F(22.5), F(7.6)), 'VOICE-01', font=f_micro, fill=(142, 145, 136, 255))
    for i in range(3):
        sq_x = 81.5 + i * 4.6
        col_sq = (255, 230, 0, 235) if i == 0 else (86, 90, 70, 235)
        d.rectangle([F(sq_x), F(11.2), F(sq_x + 2.4), F(13.6)], fill=col_sq)

    # ---- 刻度表盘 ----
    ccx, ccy = CX, CY
    d.ellipse([F(ccx - 40.5), F(ccy - 40.5), F(ccx + 40.5), F(ccy + 40.5)],
              outline=(58, 62, 47, 255), width=max(1, round(F(0.9))))
    # 黄色弧段（仪表感）
    d.arc([F(ccx - 40.5), F(ccy - 40.5), F(ccx + 40.5), F(ccy + 40.5)],
          start=196, end=236, fill=(255, 230, 0, 235), width=max(1, round(F(1.6))))
    d.arc([F(ccx - 40.5), F(ccy - 40.5), F(ccx + 40.5), F(ccy + 40.5)],
          start=20, end=52, fill=(120, 124, 100, 200), width=max(1, round(F(1.1))))
    # 刻度线
    for ang in range(0, 360, 45):
        a = math.radians(ang + 22.5)
        r0, r1 = 37.2, 40.5
        d.line([(F(ccx + r0 * math.cos(a)), F(ccy + r0 * math.sin(a))),
                (F(ccx + r1 * math.cos(a)), F(ccy + r1 * math.sin(a)))],
               fill=(84, 88, 68, 255), width=max(1, round(F(0.9))))

    # 凹槽（按钮底座）
    d.ellipse([F(ccx - 34.2), F(ccy - 34.2), F(ccx + 34.2), F(ccy + 34.2)],
              fill=(7, 8, 5, 255), outline=(44, 47, 34, 255), width=max(1, round(F(1.0))))
    # 凹槽内阴影（上深下亮，表现凹陷）
    well = Image.new('RGBA', (Nw, Nh), (0, 0, 0, 0))
    wd = ImageDraw.Draw(well)
    wd.ellipse([F(ccx - 30), F(ccy - 34), F(ccx + 30), F(ccy + 26)], fill=(0, 0, 0, 110))
    well = well.filter(ImageFilter.GaussianBlur(F(4)))
    wmask = Image.new('L', (Nw, Nh), 0)
    ImageDraw.Draw(wmask).ellipse([F(ccx - 34), F(ccy - 34), F(ccx + 34), F(ccy + 34)], fill=255)
    well.putalpha(ImageChops.multiply(well.getchannel('A'), wmask))
    img = Image.alpha_composite(img, well)
    d = ImageDraw.Draw(img)

    # ---- 八边形按钮（渐变 + 发光 + 浮雕边） ----
    R = 28.0
    if state == 'idle':
        glow_col, glow_a = (255, 230, 0), 80
        top, bot = (255, 238, 112), (208, 168, 0)
        hi, lo = (255, 252, 196, 215), (96, 76, 0, 120)
        glyph_col = (18, 20, 13, 255)
    elif state == 'listening':
        glow_col, glow_a = (255, 86, 54), 110
        top, bot = (255, 132, 100), (186, 32, 20)
        hi, lo = (255, 220, 202, 200), (92, 14, 6, 130)
        glyph_col = (20, 14, 10, 255)
    else:  # recognizing
        glow_col, glow_a = (255, 230, 0), 42
        top = bot = (29, 33, 23)
        hi, lo = None, None
        glyph_col = (255, 230, 0, 255)

    # 外发光
    glow = Image.new('RGBA', (Nw, Nh), (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(octagon(F(ccx), F(ccy), F(R + 6)), fill=glow_col + (glow_a,))
    glow = glow.filter(ImageFilter.GaussianBlur(F(6.5)))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)

    # 按钮本体
    poly = octagon(F(ccx), F(ccy), F(R))
    if state == 'recognizing':
        d.polygon(poly, fill=top + (255,))
        d.line(poly + [poly[0]], fill=(255, 230, 0, 235), width=max(1, round(F(1.5))), joint='curve')
    else:
        bmask = Image.new('L', (Nw, Nh), 0)
        ImageDraw.Draw(bmask).polygon(poly, fill=255)
        strip2 = Image.new('RGB', (1, 256))
        for i in range(256):
            t = i / 255.0
            strip2.putpixel((0, i), tuple(round(top[j] + (bot[j] - top[j]) * t) for j in range(3)))
        img.paste(strip2.resize((Nw, Nh)).convert('RGBA'), (0, 0), bmask)
        d = ImageDraw.Draw(img)
        # 顶部受光斜切边 + 底部暗边
        d.line(poly + [poly[0]], fill=hi, width=max(1, round(F(1.1))), joint='curve')
        # 内嵌细线（层次）
        inner = octagon(F(ccx), F(ccy), F(R - 3.6))
        d.line(inner + [inner[0]], fill=lo, width=max(1, round(F(0.9))), joint='curve')
        # 左上小高光块（玻璃感）
        hl = octagon(F(ccx - 6.5), F(ccy - 7.5), F(R * 0.34), rot=math.pi / 8)
        hlayer = Image.new('RGBA', (Nw, Nh), (0, 0, 0, 0))
        ImageDraw.Draw(hlayer).polygon(hl, fill=(255, 255, 255, 46))
        hlayer = hlayer.filter(ImageFilter.GaussianBlur(F(2.2)))
        hm = ImageChops.multiply(hlayer.getchannel('A'), bmask)
        hlayer.putalpha(hm)
        img = Image.alpha_composite(img, hlayer)
        d = ImageDraw.Draw(img)

    # ---- 麦克风图标（lucide 比例，居中于按钮） ----
    K = F(1.72)
    gcx, gcy = F(ccx), F(ccy + 1.0)

    def U(x, y):
        return (gcx + (x - 12) * K, gcy + (y - 12) * K)

    sw = max(2, round(2 * K))
    ax, ay = U(9, 2)
    bx, by = U(15, 15)
    d.rounded_rectangle([ax, ay, bx, by], radius=round(3 * K), fill=glyph_col)
    rr = 7 * K
    d.arc([gcx - rr, gcy - rr, gcx + rr, gcy + rr], start=0, end=180, fill=glyph_col, width=sw)
    sx, sy = U(12, 19)
    _, sb = U(12, 22)
    d.line([(sx, sy - sw * 0.25), (sx, sb)], fill=glyph_col, width=sw)
    lx, ly = U(8, 22)
    rx, _ = U(16, 22)
    d.line([(lx, ly), (rx, ly)], fill=glyph_col, width=sw)

    # ---- 底部说明文字的分隔线 ----
    d.line([(F(20), F(92.5)), (F(84), F(92.5))], fill=(54, 58, 43, 255), width=max(1, round(F(0.8))))
    d.line([(F(46), F(92.5)), (F(58), F(92.5))], fill=(255, 230, 0, 220), width=max(1, round(F(1.2))))

    return img.resize((px_w, px_h), Image.LANCZOS)


# ---------------- 浮窗 ----------------
class Widget:
    def __init__(self, root):
        self.root = root
        self.state = 'idle'
        self.events = queue.Queue()
        self.stop_now = threading.Event()
        self.engine_ok = None  # None=尚未检查；首次检查若没起服务会自动拉起
        self.prev_hwnd = 0
        self.listen_t0 = 0.0
        self.last_text = ''
        self.caption_reset_job = None
        self._press = None
        self._drag_origin = (0, 0)
        self._win_origin = (0, 0)
        self._moved = False

        self.topmost_var = tk.BooleanVar(value=True)
        self.auto_var = tk.BooleanVar(value=True)

        self.build()
        root.after(60, self._poll)
        root.after(250, self._engine_watch)

    # ---------- 界面 ----------
    def build(self):
        r = self.root
        r.overrideredirect(True)
        r.configure(bg=KEY)
        r.attributes('-transparentcolor', KEY)
        r.attributes('-topmost', True)

        try:
            S = ctypes.windll.user32.GetDpiForSystem() / 96.0
        except Exception:
            S = r.winfo_fpixels('1i') / 96.0
        S = max(1.0, min(3.0, float(S)))
        self.S = S
        self.Wp, self.Hp = round(DESIGN_W * S), round(DESIGN_H * S)
        self.CXp, self.CYp = round(CX * S), round(CY * S)
        Wp, Hp = self.Wp, self.Hp

        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        x, y = self._load_pos()
        if x is None:
            x = sw - Wp - round(26 * S)
            y = int(sh * 0.60)
        x = max(0, min(sw - Wp, x))
        y = max(0, min(sh - Hp, y))
        r.geometry('%dx%d+%d+%d' % (Wp, Hp, x, y))

        cv = tk.Canvas(r, width=Wp, height=Hp, bg=KEY, highlightthickness=0, bd=0)
        cv.pack(fill='both', expand=True)
        self.cv = cv

        # PIL 超采样绘制的三态底图（渐变 / 发光 / 浮雕 / 刻度表盘）
        self.images = {}
        for st in ('idle', 'listening', 'recognizing'):
            self.images[st] = ImageTk.PhotoImage(render_widget(st, S))
        self.bg = cv.create_image(0, 0, anchor='nw', image=self.images['idle'])

        # 动画层：旋转弧 + 脉冲圈（仅在录音 / 识别时显示）
        Rpx = 40.5 * S
        self.rot_arc = cv.create_arc(self.CXp - Rpx, self.CYp - Rpx, self.CXp + Rpx, self.CYp + Rpx,
                                     start=40, extent=90, style='arc', outline=YELLOW,
                                     width=max(2, round(1.5 * S)), state='hidden')
        self.pulse_ring = cv.create_oval(self.CXp - 30 * S, self.CYp - 30 * S,
                                         self.CXp + 30 * S, self.CYp + 30 * S,
                                         outline='', width=max(2, round(1.4 * S)), state='hidden')

        # 底部说明文字（画在不透明卡片上，边缘清晰）
        self.cap = cv.create_text(self.CXp, round(106.5 * S), text='点击说话',
                                  font=(CN, -max(10, round(11.8 * S))), fill=GRAY)

        # 鼠标：左键点击 / 拖动；右键菜单
        cv.bind('<ButtonPress-1>', self._on_press)
        cv.bind('<B1-Motion>', self._on_motion)
        cv.bind('<ButtonRelease-1>', self._on_release)
        cv.bind('<Enter>', lambda e: cv.configure(cursor='hand2'))
        cv.bind('<Leave>', lambda e: cv.configure(cursor=''))

        self.menu = tk.Menu(r, tearoff=0, bg='#1a1c17', fg=WHITE, activebackground=YELLOW,
                            activeforeground='#111310', bd=0)
        self.menu.add_checkbutton(label='置顶', variable=self.topmost_var, command=self._apply_topmost)
        self.menu.add_checkbutton(label='自动粘贴到刚才的窗口', variable=self.auto_var)
        self.menu.add_separator()
        self.menu.add_command(label='复制上次结果', command=self._copy_last)
        self.menu.add_separator()
        self.menu.add_command(label='退出语音浮窗', command=r.destroy)
        cv.bind('<Button-3>', self._show_menu)

    def _show_menu(self, e):
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def _apply_topmost(self):
        self.root.attributes('-topmost', bool(self.topmost_var.get()))

    def _load_pos(self):
        try:
            with open(POS_FILE, 'r', encoding='utf-8') as f:
                d = json.load(f)
            return int(d['x']), int(d['y'])
        except Exception:
            return None, None

    def _save_pos(self):
        try:
            with open(POS_FILE, 'w', encoding='utf-8') as f:
                json.dump({'x': self.root.winfo_x(), 'y': self.root.winfo_y()}, f)
        except Exception:
            pass

    # ---------- 拖动 / 点击 ----------
    def _on_press(self, e):
        self._press = (e.x_root, e.y_root)
        self._win_origin = (self.root.winfo_x(), self.root.winfo_y())
        self._moved = False

    def _on_motion(self, e):
        if self._press is None:
            return
        dx = e.x_root - self._press[0]
        dy = e.y_root - self._press[1]
        if abs(dx) + abs(dy) > 4:
            self._moved = True
        if self._moved:
            self.root.geometry('+%d+%d' % (self._win_origin[0] + dx, self._win_origin[1] + dy))

    def _on_release(self, e):
        if self._press is None:
            return
        was_moved = self._moved
        self._press = None
        self._moved = False
        if was_moved:
            self._save_pos()
        else:
            self.on_mic()

    # ---------- 文案 ----------
    def set_caption(self, text, color=GRAY, reset_after=None):
        if self.caption_reset_job is not None:
            try:
                self.root.after_cancel(self.caption_reset_job)
            except Exception:
                pass
            self.caption_reset_job = None
        self.cv.itemconfig(self.cap, text=text, fill=color)
        self._fit_chip()
        if reset_after:
            self.caption_reset_job = self.root.after(reset_after, self._reset_caption)

    def _fit_chip(self):
        pass

    def _reset_caption(self):
        self.caption_reset_job = None
        if self.state == 'idle':
            self.cv.itemconfig(self.cap, text='点击说话', fill=GRAY)

    def _set_look(self, st):
        cv = self.cv
        if st not in self.images:
            st = 'idle'
        cv.itemconfig(self.bg, image=self.images[st])
        if st == 'listening':
            cv.itemconfig(self.rot_arc, state='normal', start=40, extent=95)
            cv.itemconfig(self.pulse_ring, state='normal')
        elif st == 'recognizing':
            cv.itemconfig(self.rot_arc, state='normal', start=0, extent=115)
            cv.itemconfig(self.pulse_ring, state='hidden')
        else:
            cv.itemconfig(self.rot_arc, state='hidden')
            cv.itemconfig(self.pulse_ring, state='hidden')

    # ---------- 引擎 ----------
    def _engine_watch(self):
        ok = port_listening()
        if ok != self.engine_ok:
            self.engine_ok = ok
            if ok:
                if self.state == 'idle' and not self.caption_reset_job:
                    self.set_caption('点击说话', GRAY)
            else:
                self._start_engine()
                if self.state == 'idle':
                    self.set_caption('引擎启动中…', YELLOW_DIM)
        self.root.after(1200, self._engine_watch)

    def _start_engine(self):
        if pids_of('start_server.exe'):
            return
        try:
            env = os.environ.copy()
            env['PATH'] = ROOT + os.pathsep + env.get('PATH', '')
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 6
            subprocess.Popen([SERVER_EXE], cwd=ROOT, env=env, startupinfo=si,
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
        except Exception:
            pass

    def _ensure_engine(self):
        if port_listening():
            return True
        self._start_engine()
        for _ in range(40):
            time.sleep(0.5)
            if port_listening():
                return True
        return False

    # ---------- 点击麦克风 ----------
    def on_mic(self):
        if self.state == 'recognizing':
            return
        if self.state == 'idle':
            self.state = 'listening'
            self.listen_t0 = time.time()
            self.stop_now.clear()
            if self.caption_reset_job is not None:
                try:
                    self.root.after_cancel(self.caption_reset_job)
                except Exception:
                    pass
                self.caption_reset_job = None
            self._set_look('listening')
            self.set_caption('● 0.0s 点此结束', RED)
            threading.Thread(target=self._record_worker, daemon=True).start()
        elif self.state == 'listening':
            self.stop_now.set()

    # ---------- 录音（手动点击结束，不说话不会自动停） ----------
    def _record_worker(self):
        q = queue.Queue()

        def cb(indata, frames, t, status):
            q.put(indata[:, 0].copy())

        try:
            stream = sd.InputStream(samplerate=SR, channels=1, dtype='float32',
                                    blocksize=BLOCK, callback=cb)
            stream.start()
        except Exception as e:
            self.events.put(('error', '麦克风打不开：%s' % e))
            return

        blocks = []
        rms_list = []
        calib = []
        noise = 0.004
        try:
            while True:
                if self.stop_now.is_set():
                    break
                try:
                    block = q.get(timeout=0.1)
                except queue.Empty:
                    continue
                rms = float(np.sqrt(np.mean(np.square(block))) + 1e-9)
                blocks.append(block)
                rms_list.append(rms)

                if len(calib) < 5:
                    calib.append(rms)
                    noise = sum(calib) / len(calib)
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

        if not blocks:
            self.events.put(('nospeech',))
            return

        thr = max(noise * 3.2, 0.008)
        idx = [i for i, r in enumerate(rms_list) if r > thr]
        if not idx:
            self.events.put(('nospeech',))
            return
        i0 = max(0, idx[0] - 6)
        i1 = min(len(blocks), idx[-1] + 7)
        audio = np.concatenate(blocks[i0:i1])
        pcm16 = np.ascontiguousarray(audio[::3], dtype=np.float32)

        self.events.put(('recognizing',))
        try:
            if not self._ensure_engine():
                self.events.put(('error', '引擎没启动成功'))
                return
            text, cost = recognize_pcm(pcm16)
            text = apply_hot(text).strip()
            if text:
                self.events.put(('result', text, cost))
            else:
                self.events.put(('empty',))
        except Exception as e:
            self.events.put(('error', '识别失败：%s' % e))

    # ---------- 轮询 ----------
    def _poll(self):
        try:
            while True:
                self._handle(self.events.get_nowait())
        except queue.Empty:
            pass
        cv = self.cv
        S = self.S
        if self.state == 'listening':
            el = time.time() - self.listen_t0
            cv.itemconfig(self.cap, text='● %.1fs 点此结束' % el, fill='#FF5A45')
            cv.itemconfig(self.rot_arc, start=(time.time() * 160) % 360, extent=95)
            phase = (time.time() * 1.25) % 1.0
            r = (30 + 9 * phase) * S
            cv.coords(self.pulse_ring, self.CXp - r, self.CYp - r, self.CXp + r, self.CYp + r)
            cv.itemconfig(self.pulse_ring, outline='#FF4B3A')
        elif self.state == 'recognizing':
            cv.itemconfig(self.cap, text='识别中…', fill=YELLOW)
            cv.itemconfig(self.rot_arc, start=(time.time() * 240) % 360, extent=115)
        self._watch_foreground()
        self.root.after(50, self._poll)

    def _handle(self, ev):
        kind = ev[0]
        if kind == 'recognizing':
            self.state = 'recognizing'
            self._set_look('recognizing')
        elif kind == 'result':
            text, cost = ev[1], ev[2]
            self.last_text = text
            self.state = 'idle'
            self._set_look('idle')
            if bool(self.auto_var.get()):
                self._copy_text(text)
                self.root.update_idletasks()
                ok = self._paste_to_prev()
                _dbg('result ok=%s text=%s' % (ok, text))
                if ok:
                    self.set_caption('✓ 已粘贴', YELLOW, 1800)
                else:
                    self.set_caption('✓ 已复制', YELLOW, 1800)
            else:
                self._copy_text(text)
                self.set_caption('✓ 已复制', YELLOW, 1800)
        elif kind == 'empty':
            self.state = 'idle'
            self._set_look('idle')
            self.set_caption('没听清 · 再试', RED, 2200)
        elif kind == 'nospeech':
            self.state = 'idle'
            self._set_look('idle')
            self.set_caption('没听到声音', RED, 2200)
        elif kind == 'error':
            self.state = 'idle'
            self._set_look('idle')
            _dbg('handle error %s' % (ev[1] if len(ev) > 1 else ''))
            self.set_caption('出错 · 再试', RED, 2600)

    # ---------- 剪贴板 / 自动粘贴 ----------
    def _copy_text(self, text):
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()

    def _copy_last(self):
        if self.last_text:
            self._copy_text(self.last_text)
            self.set_caption('✓ 已复制上次', YELLOW, 1500)
        else:
            self.set_caption('还没有识别结果', GRAY, 1500)

    def _watch_foreground(self):
        try:
            u = ctypes.windll.user32
            h = u.GetForegroundWindow()
            if not h:
                return
            pid = wt.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == os.getpid():
                return
            if is_transient(h):
                return
            if not u.IsWindowVisible(h):
                return
            if int(h) != self.prev_hwnd:
                cls = ctypes.create_unicode_buffer(128)
                u.GetClassNameW(h, cls, 128)
                _dbg('prev -> %s cls=%s pid=%s' % (h, cls.value, pid.value))
            self.prev_hwnd = int(h)
        except Exception:
            pass

    def _paste_to_prev(self):
        h = self.prev_hwnd
        _dbg('paste target=%s' % h)
        if not h:
            return False
        try:
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            if not u.IsWindow(h):
                _dbg('target window gone')
                return False
            if u.IsIconic(h):
                u.ShowWindow(h, 9)
            u.AllowSetForegroundWindow(0xFFFFFFFF)
            fg = u.GetForegroundWindow()
            fg_tid = u.GetWindowThreadProcessId(fg, None)
            cur_tid = k.GetCurrentThreadId()
            u.AttachThreadInput(cur_tid, fg_tid, True)
            u.BringWindowToTop(h)
            r = u.SetForegroundWindow(h)
            u.AttachThreadInput(cur_tid, fg_tid, False)
            ok = False
            for _ in range(25):
                time.sleep(0.02)
                if u.GetForegroundWindow() == h:
                    ok = True
                    break
            _dbg('SetForegroundWindow=%s fg=%s ok=%s' % (r, u.GetForegroundWindow(), ok))
            if not ok:
                return False
            time.sleep(0.15)
            VK_CONTROL, VK_V, KEYUP = 0x11, 0x56, 2
            u.keybd_event(VK_CONTROL, 0, 0, 0)
            time.sleep(0.02)
            u.keybd_event(VK_V, 0, 0, 0)
            time.sleep(0.02)
            u.keybd_event(VK_V, 0, KEYUP, 0)
            time.sleep(0.02)
            u.keybd_event(VK_CONTROL, 0, KEYUP, 0)
            return True
        except Exception:
            return False

    # ---------- 测试钩子 ----------
    def inject_file(self, path):
        def run():
            try:
                _dbg('inject start %s' % path)
                ff = os.path.join(ROOT, 'ffmpeg.exe')
                r = subprocess.run([ff, '-v', 'error', '-i', path, '-f', 'f32le', '-ac', '1', '-ar', '16000', '-'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                pcm = np.frombuffer(r.stdout, dtype=np.float32).copy()
                _dbg('inject pcm=%d' % len(pcm))
                if not self._ensure_engine():
                    _dbg('inject engine failed')
                    self.events.put(('error', '引擎没启动成功'))
                    return
                self.events.put(('recognizing',))
                time.sleep(1.0)
                try:
                    text, cost = recognize_pcm(pcm)
                    _dbg('inject recog ok cost=%.2f text=%s' % (cost, text))
                    self.events.put(('result', apply_hot(text).strip(), cost))
                except Exception as e:
                    _dbg('inject recog err %r' % e)
                    self.events.put(('error', '识别失败：%s' % e))
            except Exception:
                import traceback
                _dbg('inject fatal ' + traceback.format_exc())
        threading.Thread(target=run, daemon=True).start()

    def fake_listening(self, seconds=8):
        self.state = 'listening'
        self.listen_t0 = time.time()
        self.stop_now.clear()
        self._set_look('listening')

        def end_later():
            time.sleep(seconds)
            if self.state == 'listening':
                self.events.put(('nospeech',))
        threading.Thread(target=end_later, daemon=True).start()


def main():
    # 单实例：已有一个浮窗在跑就不再开第二个（除非是测试模式）
    if not any(a.startswith('--test') for a in sys.argv):
        try:
            k32 = ctypes.windll.kernel32
            k32.CreateMutexW(None, False, 'Local\\CapsWriterVoiceBallWidget')
            if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                sys.exit(0)
        except Exception:
            pass
    # 先记住启动前的前台窗口（浮窗创建时可能抢走前台）
    try:
        hwnd_before = ctypes.windll.user32.GetForegroundWindow()
    except Exception:
        hwnd_before = 0
    root = tk.Tk()
    w = Widget(root)
    if hwnd_before:
        try:
            pid0 = wt.DWORD()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd_before, ctypes.byref(pid0))
            if pid0.value != os.getpid() and ctypes.windll.user32.IsWindowVisible(hwnd_before) and not is_transient(hwnd_before):
                w.prev_hwnd = int(hwnd_before)
                _dbg('startup prev_hwnd=%s' % w.prev_hwnd)
        except Exception:
            pass

    test_file = None
    if '--test-file' in sys.argv:
        i = sys.argv.index('--test-file')
        if i + 1 < len(sys.argv):
            test_file = sys.argv[i + 1]
    delay = 1.2
    if '--test-delay' in sys.argv:
        j = sys.argv.index('--test-delay')
        if j + 1 < len(sys.argv):
            delay = float(sys.argv[j + 1])
    if test_file:
        root.after(int(delay * 1000), lambda: w.inject_file(test_file))
    if '--test-listen' in sys.argv:
        root.after(600, lambda: w.fake_listening(10))
    if '--test-proc' in sys.argv:
        root.after(500, lambda: w.events.put(('recognizing',)))

    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.user32.ShowWindow(hwnd, 9)
    except Exception:
        pass
    root.mainloop()


if __name__ == '__main__':
    main()