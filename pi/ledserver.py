#!/usr/bin/env python3
"""Tiny HTTP server that drives the piano LED strip.
Run: sudo ~/leds/bin/python ~/ledserver.py   (port 8778)

Endpoints (JSON bodies, CORS open so the browser app can call it):
  GET  /health                          -> {"ok": true, "count": N, "mapped": bool}
  POST /leds  {"on": [i, ...], "color": [r, g, b]}   light raw LED indices (0-based), rest off
  POST /keys  {"notes": [midi, ...], "color": [r, g, b]}  light keys using ~/keymap.json
  POST /keys  {"keys": [{"note": midi, "color": [r, g, b]}, ...]}  per-key colours
  POST /clear                           -> all off
  POST /ping                            -> keep the current lights on (clients send this every few s)
  GET  /state                           -> LED indices lit now and seconds since last client message
Lights switch off by themselves if no client message arrives for 20 s. The strip
is only written when something changes.
keymap.json: {"count": N, "keys": {"21": [i, j], ..., "108": [i, j]}}  (MIDI note -> LED indices)
"""
import json
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from rpi_ws281x import PixelStrip, Color, ws

PORT = 8778
LED_COUNT = 300          # driven length; extra beyond the real strip is harmless
BRIGHTNESS = 30          # out of 255. Keep low: 6A supply.
KEYMAP_PATH = os.path.expanduser("~pi/keymap.json")
DEFAULT_COLOR = (0, 255, 0)

strip = PixelStrip(LED_COUNT, 18, 800000, 10, False, BRIGHTNESS, 0, ws.WS2811_STRIP_GRB)
strip.begin()
lock = threading.Lock()


def load_keymap():
    try:
        with open(KEYMAP_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def to_color(color):
    r, g, b = (max(0, min(255, int(v))) for v in color)
    return Color(r, g, b)


clients = {}            # tab id -> last time it sent anything ("old" = page without a tab id)
events = []             # last 40 requests, for /state: [time, path, tab, leds lit]
current = {}            # what the strip should show now: {led_index: Color}
last_contact = time.time()
IDLE_CLEAR_S = 20       # no message from any client for this long -> strip off (tab closed, PC asleep...)
REFRESH_S = 0.5         # re-send the same picture this often
RESEND_S = 0.05         # and once more this soon after every change
last_push = 0.0
# Why re-send: without a level shifter the Pi's 3.3 V data is borderline for the 5 V strip, and now and
# then an LED misreads a frame (e.g. stays lit after it was told to go off). Sending the same picture
# again fixes it within moments. The real fix is a 74AHCT125 level shifter on the data wire.


def push():
    global last_push
    with lock:
        for i in range(LED_COUNT):
            strip.setPixelColor(i, current.get(i, 0))
        strip.show()
        last_push = time.time()


def show_map(colors):
    """colors: {led_index: Color}. Everything else off."""
    global current, last_contact
    current = dict(colors)
    last_contact = time.time()
    push()
    threading.Timer(RESEND_S, push).start()
    return sorted(colors)


def keeper():
    global current
    while True:
        time.sleep(0.25)
        if current and time.time() - last_contact > IDLE_CLEAR_S:
            current = {}
            push()
        elif time.time() - last_push > REFRESH_S:
            push()


threading.Thread(target=keeper, daemon=True).start()


def show(indices, color):
    c = to_color(color)
    return show_map({int(i): c for i in indices if 0 <= int(i) < LED_COUNT})


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

    def do_OPTIONS(self):
        self._send(204, {})

    def do_GET(self):
        if self.path == "/health":
            km = load_keymap()
            self._send(200, {"ok": True, "count": LED_COUNT, "mapped": bool(km)})
        elif self.path == "/state":
            now = time.time()
            self._send(200, {"lit": sorted(current), "idle_s": round(now - last_contact, 1),
                             "tabs_last_30s": {t: round(now - s, 1) for t, s in clients.items() if now - s < 30},
                             "recent": [[round(now - e[0], 2)] + e[1:] for e in events[-40:]]})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        color = data.get("color", DEFAULT_COLOR)
        tab = str(data.get("tab", "old"))[:12] if isinstance(data, dict) else "old"
        clients[tab] = time.time()
        notes = [k.get("note") for k in data.get("keys") or []] or data.get("notes") or data.get("on") or []
        events.append([time.time(), self.path, tab, sorted(notes)])
        del events[:-200]
        if self.path == "/leds":
            lit = show(data.get("on", []), color)
            self._send(200, {"lit": lit})
        elif self.path == "/keys":
            km = load_keymap()
            if not km:
                return self._send(409, {"error": "no keymap yet"})
            # either {"notes": [...], "color": c} or {"keys": [{"note": n, "color": c}, ...]}
            items = data.get("keys") or [{"note": n, "color": color} for n in data.get("notes", [])]
            colors = {}
            for item in items:
                c = to_color(item.get("color", color))
                for i in km["keys"].get(str(int(item["note"])), []):
                    if 0 <= i < LED_COUNT:
                        colors[i] = c
            self._send(200, {"lit": show_map(colors)})
        elif self.path == "/ping":
            global last_contact
            last_contact = time.time()
            self._send(200, {"lit": sorted(current)})
        elif self.path == "/clear":
            # used by the app's 💡 off/on reset: wipe the strip, then wipe it again a few times
            show([], (0, 0, 0))
            for delay in (0.15, 0.3):
                threading.Timer(delay, push).start()
            self._send(200, {"lit": []})
        else:
            self._send(404, {"error": "not found"})


def shutdown(*_):
    show([], (0, 0, 0))
    sys.exit(0)


signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)
show([], (0, 0, 0))
print(f"LED server on :{PORT}", flush=True)
try:
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
finally:
    show([], (0, 0, 0))
