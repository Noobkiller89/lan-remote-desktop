"""Escritorio Local: escritorio remoto minimo, solo red local.

PC: ejecuta este programa (o EscritorioLocal.exe).
Telefono/otro PC: abre en el navegador la direccion que muestra la consola
y escribe el PIN. No necesita APK.

Uso: escritorio_local.py [--puerto 8765] [--pin 1234] [--fps 15] [--ancho 1280] [--calidad 60]
"""
import argparse
import ctypes
import io
import ipaddress
import json
import random
import socket
import threading
import time
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageGrab

# ---------------------------------------------------------------- DPI / pantalla
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    ctypes.windll.user32.SetProcessDPIAware()

user32 = ctypes.windll.user32

# ---------------------------------------------------------------- SendInput
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


MOVE, ABS = 0x0001, 0x8000
BTN = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
WHEEL = 0x0800
KEYUP, UNICODE, EXTENDED = 0x0002, 0x0004, 0x0001

VK = {
    "enter": 0x0D, "esc": 0x1B, "backspace": 0x08, "tab": 0x09, "space": 0x20, "delete": 0x2E,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "win": 0x5B, "ctrl": 0x11, "alt": 0x12, "shift": 0x10,
    "f4": 0x73, "f5": 0x74, "f11": 0x7A, "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD,
}
for c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK[c] = ord(c.upper())
EXT_KEYS = {0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x21, 0x22, 0x2E, 0x5B}


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, dx=0, dy=0, data=0):
    return INPUT(0, _U(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))


def _key(vk, up=False):
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = (KEYUP if up else 0) | (EXTENDED if vk in EXT_KEYS else 0)
    return INPUT(1, _U(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def mover(nx, ny):
    nx = min(max(float(nx), 0.0), 1.0)
    ny = min(max(float(ny), 0.0), 1.0)
    _send(_mouse(MOVE | ABS, int(nx * 65535), int(ny * 65535)))


def boton(b, abajo):
    down, up = BTN.get(b, BTN["left"])
    _send(_mouse(down if abajo else up))


def rueda(pasos):
    _send(_mouse(WHEEL, data=int(pasos) * 120))


def texto(s):
    ins = []
    for ch in s:
        if ch == "\n":
            ins += [_key(0x0D), _key(0x0D, True)]
            continue
        b = ch.encode("utf-16-le")
        for i in range(0, len(b), 2):
            cu = int.from_bytes(b[i:i + 2], "little")
            ins.append(INPUT(1, _U(ki=KEYBDINPUT(0, cu, UNICODE, 0, 0))))
            ins.append(INPUT(1, _U(ki=KEYBDINPUT(0, cu, UNICODE | KEYUP, 0, 0))))
    if ins:
        _send(*ins)


def combo(nombres):
    vks = [VK[n] for n in nombres if n in VK]
    if not vks:
        return
    try:
        _send(*[_key(v) for v in vks])
    finally:
        # siempre soltar, en orden inverso (evita teclas pegadas)
        _send(*[_key(v, True) for v in reversed(vks)])


# ---------------------------------------------------------------- portapapeles
kernel32 = ctypes.windll.kernel32
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
_clip_lock = threading.Lock()


def _abrir_clip():
    for _ in range(20):  # otra app puede tenerlo abierto un instante
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def clip_seq():
    return int(user32.GetClipboardSequenceNumber())


def clip_leer():
    with _clip_lock:
        if not _abrir_clip():
            return None
        try:
            h = user32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return ""
            p = kernel32.GlobalLock(h)
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)
            finally:
                kernel32.GlobalUnlock(h)
        finally:
            user32.CloseClipboard()


def clip_escribir(s):
    datos = ctypes.create_unicode_buffer(s)
    tam = ctypes.sizeof(datos)
    with _clip_lock:
        if not _abrir_clip():
            return False
        try:
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(GMEM_MOVEABLE, tam)
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, datos, tam)
            kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(CF_UNICODETEXT, h):
                kernel32.GlobalFree(h)
                return False
            return True
        finally:
            user32.CloseClipboard()


# ---------------------------------------------------------------- captura
class Captura:
    """Un solo hilo captura; todos los clientes comparten el ultimo JPEG."""

    def __init__(self, fps, ancho, calidad):
        self.intervalo = 1.0 / fps
        self.ancho, self.calidad = ancho, calidad
        self.jpeg, self.n = b"", 0
        self.cond = threading.Condition()
        self.clientes = 0
        threading.Thread(target=self._bucle, daemon=True).start()

    def _bucle(self):
        while True:
            t0 = time.perf_counter()
            if self.clientes > 0:
                try:
                    img = ImageGrab.grab()  # monitor principal
                    if img.width > self.ancho:
                        alto = round(img.height * self.ancho / img.width)
                        img = img.resize((self.ancho, alto), Image.BILINEAR)
                    buf = io.BytesIO()
                    img.save(buf, "JPEG", quality=self.calidad)
                    with self.cond:
                        self.jpeg = buf.getvalue()
                        self.n += 1
                        self.cond.notify_all()
                except Exception as e:  # pantalla bloqueada, UAC, etc.
                    print("captura:", e)
                    time.sleep(0.5)
            time.sleep(max(0.0, self.intervalo - (time.perf_counter() - t0)))

    def siguiente(self, ultimo):
        with self.cond:
            self.cond.wait_for(lambda: self.n != ultimo, timeout=2)
            return self.n, self.jpeg


# ---------------------------------------------------------------- servidor
RED_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def es_local(ip):
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_loopback or a in RED_TAILSCALE


def crear_handler(pin, cap, pagina):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _ok_pin(self, q):
            return q.get("k", [""])[0] == pin

        def _resp(self, code, cuerpo=b"", tipo="text/plain"):
            self.send_response(code)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(cuerpo)

        def do_GET(self):
            if not es_local(self.client_address[0]):
                return self._resp(403, b"solo red local")
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                return self._resp(200, pagina, "text/html; charset=utf-8")
            if u.path == "/check":
                return self._resp(200 if self._ok_pin(q) else 401)
            if u.path == "/clip":  # ?solo=seq para sondear barato
                if not self._ok_pin(q):
                    return self._resp(401)
                r = {"seq": clip_seq()}
                if q.get("solo", [""])[0] != "seq":
                    r["text"] = clip_leer()
                return self._resp(200, json.dumps(r).encode(), "application/json")
            if u.path == "/stream":
                if not self._ok_pin(q):
                    return self._resp(401)
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                cap.clientes += 1
                print(f"+ video {self.client_address[0]}")
                try:
                    n = -1
                    while True:
                        n, jpg = cap.siguiente(n)
                        if not jpg:
                            continue
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                except (ConnectionError, OSError):
                    pass
                finally:
                    cap.clientes -= 1
                    print(f"- video {self.client_address[0]}")
                return
            self._resp(404)

        def do_POST(self):
            if not es_local(self.client_address[0]):
                return self._resp(403)
            u = urlparse(self.path)
            if u.path not in ("/input", "/clip") or not self._ok_pin(parse_qs(u.query)):
                return self._resp(401)
            largo = int(self.headers.get("Content-Length", 0) or 0)
            if largo > 2_000_000:
                return self._resp(413)
            if u.path == "/clip":
                try:
                    d = json.loads(self.rfile.read(largo))
                    ok = clip_escribir(str(d.get("text", "")))
                    if ok and d.get("pegar"):
                        time.sleep(0.05)
                        combo(["ctrl", "v"])
                    return self._resp(200 if ok else 503, json.dumps({"seq": clip_seq()}).encode(),
                                      "application/json")
                except Exception as e:
                    print("clip:", e)
                    return self._resp(400)
            try:
                for ev in json.loads(self.rfile.read(largo) or b"[]"):
                    t = ev.get("t")
                    if t == "move":
                        mover(ev["x"], ev["y"])
                    elif t == "down":
                        boton(ev.get("b", "left"), True)
                    elif t == "up":
                        boton(ev.get("b", "left"), False)
                    elif t == "wheel":
                        rueda(ev.get("d", 0))
                    elif t == "text":
                        texto(str(ev.get("s", ""))[:2000])
                    elif t == "keys":
                        combo([str(k).lower() for k in ev.get("k", [])][:4])
            except Exception as e:
                print("input:", e)
                return self._resp(400)
            self._resp(204)

    return H


def ip_lan():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.0.1", 9))  # no envia nada, solo elige interfaz
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    import os
    import sys
    p = argparse.ArgumentParser()
    p.add_argument("--puerto", type=int, default=8765)
    p.add_argument("--pin", default=f"{random.randint(0, 9999):04d}")
    p.add_argument("--fps", type=int, default=15)
    p.add_argument("--ancho", type=int, default=1280)
    p.add_argument("--calidad", type=int, default=60)
    a = p.parse_args()

    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(base, "cliente.html"), "rb") as f:
        pagina = f.read()

    cap = Captura(a.fps, a.ancho, a.calidad)
    srv = ThreadingHTTPServer(("0.0.0.0", a.puerto), crear_handler(a.pin, cap, pagina))
    srv.daemon_threads = True
    print("=" * 46)
    print("  ESCRITORIO LOCAL (solo red local)")
    print(f"  Abre en el telefono:  http://{ip_lan()}:{a.puerto}")
    print(f"  PIN:                  {a.pin}")
    print("  Cierra esta ventana para apagarlo.")
    print("=" * 46)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
