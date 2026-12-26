#!/usr/bin/env python3
"""Basalt panel -> Stream Deck XL.

Ports the EXPERTS map from Basalt's serve/web/app.js to PIL: one hex per cell
of the server's experts_map, fed live by the server's SSE endpoint, sliced
into 32 key tiles for the XL (8x4 grid of 96 px keys). An optional bottom
strip shows the engine state as text.

Usage:
  basalt_deck.py [--base URL] [--fps 15] [--mode full|strip] [--push]
                 [--out tiles/] [--sheet] [--frames N] [--still]
                 [--brightness 80] [--activity 0..1] [--tray] [--set-key]

The map is a still grey image while Basalt is idle. While a request runs
(prefill or decode) each cell heats in the ember scale by its expert lookups
a second, with sparks, glow and ripples. --activity fakes a load for a preview.

Without --push the tiles are written to --out for inspection or manual import
into the Stream Deck app. With --push the deck is driven over USB directly
(pip install streamdeck pillow; run on the machine the XL is plugged into).
--tray (implies --push) runs from the system tray instead of a console; the
built exe does that when started with no arguments.

--set-key opens a window to enter the Basalt API key for --base (also in the
tray menu). It is kept in Windows Credential Manager, never in a file.
"""

import argparse
import json
import math
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

KEY = 96
COLS = 8
ROWS = 4
W, H = COLS * KEY, ROWS * KEY          # 768 x 384
STRIP_H = KEY                          # bottom row reserved for state

BG = (9, 11, 13)
EMBER = (242, 102, 43)                 # strip text only; the idle map has no orange
EMBER_HOT = (255, 181, 71)
# the web panel's palette (serve/web/app.css): heat ramp, expert tiers
HEAT = [(0, (42, 51, 60)), (.30, (90, 42, 30)), (.48, (184, 64, 26)),
        (.64, (242, 102, 43)), (.82, (255, 181, 71)), (1, (255, 241, 214))]
TIER_COL = [(194, 202, 208), (154, 134, 224), (94, 106, 117), (233, 195, 65)]
RAM_FILL, RAM_EDGE = (18, 22, 26), (86, 97, 108)
MAP_CELLS = 576                        # cells in the engine's map
HEX_GAP = 2                            # px between hexes
SUPERSAMPLE = 2                        # draw the hex field at 2x for smooth edges
FULL_TOK_S = 250.0                     # decode speed that counts as flat out
PREFILL_LEVEL = 0.6                    # activity level while the prompt is read

# ---------------------------------------------------------------- bitmap font
# 5x7 glyphs, rows top to bottom. Only what the state strip needs.
_FONT = {
    "A": "01110 10001 10001 11111 10001 10001 10001",
    "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110",
    "D": "11100 10010 10001 10001 10001 10010 11100",
    "E": "11111 10000 11110 10000 10000 10000 11111",
    "F": "11111 10000 11110 10000 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111",
    "H": "10001 10001 11111 10001 10001 10001 10001",
    "I": "11111 00100 00100 00100 00100 00100 11111",
    "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001",
    "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001",
    "N": "10001 11001 10101 10011 10001 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110",
    "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101",
    "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110",
    "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110",
    "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 11011 10001",
    "X": "10001 01010 00100 00100 00100 01010 10001",
    "Y": "10001 01010 00100 00100 00100 00100 00100",
    "Z": "11111 00001 00010 00100 01000 10000 11111",
    "0": "01110 10001 10011 10101 11001 10001 01110",
    "1": "00100 01100 00100 00100 00100 00100 11111",
    "2": "01110 10001 00001 00110 01000 10000 11111",
    "3": "11111 00010 00100 00010 00001 10001 01110",
    "4": "00010 00110 01010 10010 11111 00010 00010",
    "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "01110 10000 10000 11110 10001 10001 01110",
    "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110",
    "9": "01110 10001 10001 01111 00001 00001 01110",
    " ": "00000 00000 00000 00000 00000 00000 00000",
    ":": "00000 00100 00100 00000 00100 00100 00000",
    ".": "00000 00000 00000 00000 00000 01100 01100",
    "/": "00001 00010 00010 00100 01000 01000 10000",
    "-": "00000 00000 00000 11111 00000 00000 00000",
    "%": "11001 11010 00010 00100 01000 01011 10011",
}
GLYPH_W, GLYPH_H = 5, 7


def draw_text(draw, x, y, text, scale, col):
    """Draw upper-cased text with the 5x7 font; returns new x."""
    for ch in text.upper():
        rows = _FONT.get(ch, _FONT["-"]).split()
        for gy, row in enumerate(rows):
            for gx, bit in enumerate(row):
                if bit == "1":
                    draw.rectangle(
                        [x + gx * scale, y + gy * scale,
                         x + gx * scale + scale - 1, y + gy * scale + scale - 1],
                        fill=col)
        x += (GLYPH_W + 1) * scale
    return x


def text_w(text, scale):
    return len(text) * (GLYPH_W + 1) * scale - scale


# ---------------------------------------------------------------- expert map
# A port of the EXPERTS map in Basalt's serve/web/app.js (actFeed/actFrame):
# one hex per cell of the server's experts_map, grey at rest, heated in the
# ember scale by each cell's lookups a second, with sparks, glow and ripples.
def mix(a, b, f):
    return tuple(round(x + (y - x) * f) for x, y in zip(a, b))


def _heat_at(t):
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(HEAT, HEAT[1:]):
        if t <= t1:
            return mix(c0, c1, (t - t0) / (t1 - t0))
    return HEAT[-1][1]


HEAT_LUT = [_heat_at(i / 255) for i in range(256)]


def heat_at(t):
    return HEAT_LUT[max(0, min(255, int(t * 255 + 0.5)))]


def synth_map(level, n=MAP_CELLS, _cache={}):
    """Stand-in lookup rates for --activity previews and for models that send
    no per-expert rates: a fixed spread of busy and quiet cells, re-rolled
    once a second like the server's own map."""
    if n not in _cache:
        rnd = random.Random(11)
        _cache[n] = [rnd.lognormvariate(0, 0.9) for _ in range(n)]
    weights = _cache[n]
    rnd = random.Random(int(time.monotonic()))
    return {"tier": [0] * n,
            "routed": [level * 60 * w * rnd.uniform(0.3, 1.7) for w in weights],
            "recent": [w * 20 for w in weights]}


class ExpertField:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.last_t = time.monotonic()
        self.act = 0.0           # smoothed activity, lifts recently used cells
        self.n = 0
        self.src = None          # the map object last fed, to skip repeat work
        self.rate = None
        self.rips = []           # ripples: [cell, age 0..1]
        self.idle_img = None     # the one frame shown while nothing happens
        self._build(MAP_CELLS)

    def _build(self, n):
        """Lay n hexes out as the largest grid that fits (app.js mapLayout)."""
        g, best = HEX_GAP, None
        for c in range(8, 91):
            w = self.w / (c + 0.5) - g
            r = math.ceil(n / c)
            h = w * 1.1547
            if w > 3 and r * (h * 0.75 + g * 0.87) + h * 0.25 <= self.h and (
                    best is None or w > best[2]):
                best = (c, r, w, h)
        c, r, w, h = best or (40, math.ceil(n / 40), 8, 9.2)
        sx, sy = w + g, h * 0.75 + g * 0.87
        ox = (self.w - (c * sx + sx / 2 - g)) / 2
        oy = (self.h - (r * sy + h * 0.25)) / 2
        self.n, self.cols, self.R = n, c, h / 2
        self.xy = [(ox + w / 2 + (i % c) * sx + ((i // c) % 2) * sx / 2,
                    oy + h / 2 + (i // c) * sy) for i in range(n)]
        self.near = []
        for i in range(n):
            row, col = divmod(i, c)
            shift = col if row % 2 else col - 1
            cand = [(row, col - 1), (row, col + 1), (row - 1, shift),
                    (row - 1, shift + 1), (row + 1, shift), (row + 1, shift + 1)]
            self.near.append([rr * c + cc for rr, cc in cand
                              if 0 <= cc < c and 0 <= rr and rr * c + cc < n])
        self.unit = [(math.cos(math.pi / 3 * k - math.pi / 2),
                      math.sin(math.pi / 3 * k - math.pi / 2)) for k in range(6)]
        rnd = random.Random(7)
        self.tex = [rnd.uniform(0.11, 0.19) for _ in range(n)]   # stone grain
        self.heat = [0.0] * n
        self.spark = [0.0] * n
        self.tier = [0] * n
        self.lift = [0.0] * n
        self.rate, self.rips, self.idle_img = None, [], None

    def feed(self, emap):
        """Take the server's experts_map (or None). Rates are lookups a second
        per cell; the heat scale runs from the quieter cells (30th percentile)
        to the busy end (97th), so a cell glows for being busier than most."""
        if emap is self.src:
            return
        self.src = emap
        tier = (emap or {}).get("tier") or []
        if tier and len(tier) != self.n:
            self._build(len(tier))
        if tier and tier != self.tier:
            self.tier, self.idle_img = list(tier), None
        rates = (emap or {}).get("routed")
        if not rates or len(rates) != self.n:
            self.rate = None
            return
        self.rate = [v if v and v > 0 else 0.0 for v in rates]
        ordered = sorted(self.rate)
        self.base = ordered[int(self.n * 0.3)]
        self.scale = max(1.0, ordered[min(self.n - 1, int(self.n * 0.97))] - self.base)
        self.spr = sum(self.rate)
        recent = emap.get("recent") or []
        if len(recent) == self.n:
            med = sorted(recent)[self.n >> 1] or 1
            self.lift = [0.26 * (1 - math.exp(-(v or 0) / med / 6)) for v in recent]

    def _hex(self, i, radius, ss):
        x, y = self.xy[i]
        return [((x + ux * radius) * ss, (y + uy * radius) * ss) for ux, uy in self.unit]

    def frame(self, still=False, level=0.0):
        """One frame. level 0 means nothing is running: the heat cools, and
        once it has the same grey frame is returned until work starts again."""
        now = time.monotonic()
        dt = 0.0 if still else min(0.25, now - self.last_t)
        self.last_t = now
        live = level > 0 and self.rate is not None
        self.act = level if still else self.act + (level - self.act) * (1 - math.exp(-dt / 0.6))
        up, down = 1 - math.exp(-dt / 0.25), 1 - math.exp(-dt / 1.4)
        fade = math.exp(-dt / 0.28)
        # sparks: each cell at its own rate, scaled so the map sparks ~70 a second at most
        k = min(1.0, 70 / self.spr) if live and self.spr > 0 else 0.0
        heat, spark, n = self.heat, self.spark, self.n
        busy = False
        for i in range(n):
            t = min(1.0, max(0.0, self.rate[i] - self.base) / self.scale) if live else 0.0
            h = heat[i]
            if still:
                h = t
            elif dt:
                h += (t - h) * (up if t > h else down)
            heat[i] = h
            s = spark[i] * fade if dt else spark[i]
            if dt and k and self.rate[i] > 0 and random.random() < 1 - math.exp(-self.rate[i] * k * dt):
                s = 1.0
                if t > 0.6 and len(self.rips) < 10 and random.random() < 0.12:
                    self.rips.append([i, 0.0])
            spark[i] = s
            if h >= 0.04 or s >= 0.045:
                busy = True
        self.rips = [r for r in self.rips if r[1] + dt / 0.9 < 1]
        for r in self.rips:
            r[1] += dt / 0.9
        quiet = not live and not busy and not self.rips and self.act < 0.01
        if quiet and self.idle_img is not None:
            return self.idle_img

        ss = SUPERSAMPLE
        img = Image.new("RGB", (self.w * ss, self.h * ss), BG)
        draw = ImageDraw.Draw(img)
        lifted = min(1.0, self.act * 3)
        cols = [None] * n
        glow = {}
        for i in range(n):
            tier = self.tier[i]
            if tier >= 2:      # served from RAM or SSD: a dark cell with an outline
                stone = RAM_FILL
            else:
                stone = mix(BG, TIER_COL[tier], self.tex[i] + self.lift[i] * lifted)
            h, s = heat[i], spark[i]
            v = max(h, s * 0.9)
            if v >= 0.04:
                # the ember scale by heat; a spark lifts the cell toward gold
                col = heat_at(0.3 + 0.56 * min(1.0, h + s * 0.45))
                stone = mix(stone, col, min(1.0, v * 1.15))
                if v > 0.5:    # hot cells spill a faint glow onto their neighbours
                    g = (v - 0.5) * 0.3
                    for j, share in [(i, 1.0)] + [(j, 0.5) for j in self.near[i]]:
                        a = glow.get(j, (0, 0, 0))
                        glow[j] = tuple(a[c] + col[c] * g * share for c in range(3))
            cols[i] = stone
        radius = self.R * 0.98
        for i in range(n):
            col = cols[i]
            if i in glow:
                col = tuple(min(255, round(col[c] + glow[i][c])) for c in range(3))
            outline = RAM_EDGE if self.tier[i] >= 2 and heat[i] < 0.04 and spark[i] < 0.045 else None
            draw.polygon(self._hex(i, radius, ss), fill=col, outline=outline)
            s = spark[i]
            if s > 0.3:        # the spark's bright core
                core, a = heat_at(0.9), (s - 0.3) * 0.8
                draw.polygon(self._hex(i, self.R * 0.5, ss),
                             fill=tuple(min(255, round(col[c] + core[c] * a)) for c in range(3)))
        if self.rips:
            # ripples: an ember hex outline that widens and fades over ~0.9 s
            layer = Image.new("RGB", img.size, (0, 0, 0))
            ld = ImageDraw.Draw(layer)
            for i, age in self.rips:
                a = 0.5 * (1 - age) * (1 - age)
                col = heat_at(0.7 + 0.16 * (1 - age))
                ld.polygon(self._hex(i, self.R * (1.1 + age * 2.4), ss),
                           outline=tuple(round(c * a) for c in col), width=ss)
            img = ImageChops.add(img, layer)
        out = img.resize((self.w, self.h), Image.LANCZOS) if ss > 1 else img
        if quiet:
            self.idle_img = out
        return out


# ---------------------------------------------------------------- state strip
def render_strip(state, locked, h=KEY, w=W):
    img = Image.new("RGB", (w, h), (14, 17, 20))
    draw = ImageDraw.Draw(img)
    scale = 2
    pad = 10
    if locked:
        draw_text(draw, pad, pad + 6, "BASALT LOCKED", scale, (150, 160, 170))
        return img
    if state is None:
        draw_text(draw, pad, pad + 6, "BASALT CONNECTING", scale, (120, 130, 140))
        return img
    pitch = (GLYPH_W + 1) * scale
    grey = (140, 150, 160)
    y1, y2, bar_y = 14, 44, 74

    def fit(text, x, right_edge):
        return text[:max(0, (right_edge - x) // pitch)]

    eng = state.get("engine") or {}
    live = state.get("live") or {}
    slots = state.get("slots") or []
    slot = slots[0] if slots else {}
    reqs = state.get("requests") or []

    # line 1: name, model, version
    x = draw_text(draw, pad, y1, "BASALT ", scale, EMBER)
    model = f"{eng.get('model') or 'NO MODEL'} {eng.get('version') or ''}".strip()
    draw_text(draw, x, y1, fit(model, x, w - pad), scale, (170, 180, 190))

    # line 2 right: context use
    used = slot.get("ctx_used")
    ctx_max = slot.get("n_ctx") or eng.get("context")
    frac = None
    right_x = w - pad
    if isinstance(used, (int, float)) and ctx_max:
        frac = max(0.0, min(1.0, used / ctx_max))
        k = lambda n: f"{int(n) // 1000}K" if n >= 1000 else str(int(n))
        ctx = f"CTX {k(used)}/{k(ctx_max)} {round(frac * 100)}%"
        right_x = w - pad - text_w(ctx, scale)
        draw_text(draw, right_x, y2, ctx, scale, grey)

    # line 2 left: engine state and speed
    st = str(live.get("state") or slot.get("state") or "-")
    active = st.lower() != "idle"
    x = draw_text(draw, pad, y2, fit(st + "  ", pad, right_x), scale,
                  EMBER_HOT if active else grey)
    tok = live.get("tok_s") or slot.get("tok_s")
    speed = ""
    if active and tok:
        speed = f"{tok:.0f} T/S"
    elif reqs and reqs[0].get("decode_tok_s"):
        speed = f"LAST {reqs[0]['decode_tok_s']:.0f} T/S"
    draw_text(draw, x, y2, fit(speed, x, right_x - pitch), scale,
              EMBER if active else grey)

    # context bar
    if frac is not None:
        draw.rectangle([pad, bar_y, w - pad - 1, bar_y + 5], fill=(30, 36, 42))
        fill_w = round((w - 2 * pad) * frac)
        if fill_w > 0:
            draw.rectangle([pad, bar_y, pad + fill_w - 1, bar_y + 5], fill=EMBER)
    return img


# ---------------------------------------------------------------- API key
# The key lives in Windows Credential Manager, which encrypts it under the
# user's Windows login. Never print, log or pass it on a command line.
CRED_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


def _cred_target(base):
    """One entry per server, so a key is never sent to a different --base."""
    return "basalt_deck:" + base.rstrip("/")


def _cred_api():
    """(advapi32, CREDENTIALW), or an OSError where there is no such store."""
    if sys.platform != "win32":
        raise OSError("saving an API key needs Windows Credential Manager")
    import ctypes
    from ctypes import wintypes as wt

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [("Flags", wt.DWORD), ("Type", wt.DWORD),
                    ("TargetName", wt.LPWSTR), ("Comment", wt.LPWSTR),
                    ("LastWritten", wt.FILETIME),
                    ("CredentialBlobSize", wt.DWORD),
                    ("CredentialBlob", ctypes.c_void_p),
                    ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD),
                    ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR)]

    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wt.DWORD]
    api.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD,
                              ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    api.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api, CREDENTIALW


def load_key(base):
    """The saved API key for this server, or None."""
    if sys.platform != "win32":
        return None
    import ctypes
    api, cred_t = _cred_api()
    ptr = ctypes.POINTER(cred_t)()
    if not api.CredReadW(_cred_target(base), CRED_GENERIC, 0, ctypes.byref(ptr)):
        err = ctypes.get_last_error()
        if err == ERROR_NOT_FOUND:
            return None
        raise ctypes.WinError(err)
    try:
        c = ptr.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-8") or None
    finally:
        api.CredFree(ptr)


def save_key(base, key):
    import ctypes
    api, cred_t = _cred_api()
    raw = key.encode("utf-8")
    blob = ctypes.create_string_buffer(raw, len(raw))
    cred = cred_t(Type=CRED_GENERIC, TargetName=_cred_target(base),
                  Comment="Basalt API key for the Stream Deck",
                  CredentialBlobSize=len(raw),
                  CredentialBlob=ctypes.cast(blob, ctypes.c_void_p),
                  Persist=CRED_PERSIST_LOCAL_MACHINE, UserName="basalt")
    if not api.CredWriteW(ctypes.byref(cred), 0):
        raise ctypes.WinError(ctypes.get_last_error())


def delete_key(base):
    import ctypes
    api, _ = _cred_api()
    if not api.CredDeleteW(_cred_target(base), CRED_GENERIC, 0):
        err = ctypes.get_last_error()
        if err != ERROR_NOT_FOUND:
            raise ctypes.WinError(err)


def try_load_key(base):
    """load_key, but a store that cannot be read counts as no key."""
    try:
        return load_key(base)
    except (OSError, UnicodeDecodeError) as e:
        print(f"cannot read the saved API key: {type(e).__name__}")
        return None


def key_problem(key):
    """Why this text cannot be an API key, or None if it can."""
    if not key:
        return "Enter a key."
    if any(ch.isspace() or not ch.isprintable() for ch in key):
        return "The key contains a space or line break."
    return None


def key_window(base):
    """Ask for the API key in a small window and save it."""
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title("Basalt API key")
    root.resizable(False, False)
    box = ttk.Frame(root, padding=14)
    box.grid()
    ttk.Label(box, text=f"API key for {base}").grid(columnspan=2, sticky="w")
    entry = ttk.Entry(box, show="\u2022", width=46)
    entry.grid(columnspan=2, pady=(6, 4))
    note = ttk.Label(box, text="Stored encrypted in Windows Credential Manager.")
    note.grid(columnspan=2, sticky="w", pady=(0, 10))

    def save(_=None):
        key = entry.get().strip()
        problem = key_problem(key)
        if problem is None:
            try:
                save_key(base, key)
            except OSError as e:
                problem = f"Windows could not save the key (error {getattr(e, 'winerror', None)})."
        if problem is None:
            root.destroy()
        else:
            note.config(text=problem, foreground="#B00020")

    ttk.Button(box, text="Save", command=save).grid(row=3, column=0, sticky="e", padx=(0, 6))
    ttk.Button(box, text="Cancel", command=root.destroy).grid(row=3, column=1, sticky="w")
    box.columnconfigure(0, weight=1)
    root.bind("<Return>", save)
    root.bind("<Escape>", lambda _: root.destroy())
    root.attributes("-topmost", True)           # opened from the tray: come to the front
    root.after(50, lambda: (root.focus_force(), entry.focus_set()))
    root.mainloop()


def open_key_window(base):
    """Run key_window in its own process: tkinter and the tray each want a main
    thread. The child saves the key itself, so it never travels between them."""
    import os
    import subprocess
    cmd = [sys.executable]
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # the child unpacks its own copy
    else:
        cmd.append(str(Path(__file__).resolve()))
    return subprocess.Popen(cmd + ["--set-key", "--base", base], env=env)


# ---------------------------------------------------------------- SSE feed
class StateFeed(threading.Thread):
    def __init__(self, base):
        super().__init__(daemon=True)
        self.base = base.rstrip("/")
        self.lock = threading.Lock()
        self.state = None
        self.locked = False                     # or why Basalt refused us
        self.key = try_load_key(self.base)
        self.wake = threading.Event()

    def set_key(self, key):
        """Use this key from the next connect on, and cut a retry wait short."""
        with self.lock:
            self.key = key
        self.wake.set()

    def _wait(self, seconds):
        self.wake.wait(seconds)
        self.wake.clear()

    def _set(self, state, locked):
        with self.lock:
            self.state, self.locked = state, locked

    def run(self):
        while True:
            # Connect. Only a failed connect drops the last state, so a quiet
            # stream that times out and reconnects does not blank the strip.
            with self.lock:
                key = self.key
            req = urllib.request.Request(self.base + "/api/state/stream")
            if key:
                # unredirected: a redirect must not carry the key elsewhere.
                # http.client writes Latin-1, so this puts UTF-8 on the wire.
                req.add_unredirected_header(
                    "Authorization", "Bearer " + key.encode("utf-8").decode("latin-1"))
            try:
                resp = urllib.request.urlopen(req, timeout=30)
            except urllib.error.HTTPError as e:
                refused = "API key rejected" if key else "API key needed"
                self._set(None, refused if e.code == 401 else False)
                self._wait(5)
                continue
            except Exception:
                self._set(None, False)
                self._wait(3)
                continue
            try:
                with resp:
                    with self.lock:
                        self.locked = False
                    event = None
                    for raw in resp:
                        line = raw.decode("utf-8", "replace").rstrip("\r\n")
                        if line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:") and event == "state":
                            try:
                                data = json.loads(line[5:].strip())
                            except json.JSONDecodeError:
                                continue
                            if isinstance(data, dict):
                                with self.lock:
                                    self.state = data
            except Exception:
                pass
            self._wait(1)

    def snapshot(self):
        with self.lock:
            return self.state, self.locked


def activity_of(state):
    """How hard Basalt is working: 0 when no slot is busy (the map goes
    still), PREFILL_LEVEL while a prompt is being read, and 0.35..1 while
    decoding, scaled by the fastest slot's decode speed."""
    slots = (state or {}).get("slots") or []
    states = [str(s.get("state") or "idle").lower() for s in slots]
    if "decoding" in states:
        tok = max((s.get("tok_s") or 0) for s in slots)
        return 0.35 + 0.65 * min(1.0, tok / FULL_TOK_S)
    if "prefill" in states or any(s.get("is_processing") for s in slots):
        return PREFILL_LEVEL
    return 0.0


# ---------------------------------------------------------------- deck output
class DeckLink:
    """The Stream Deck XL over USB: sends only changed keys, survives replugs."""

    RETRY_S = 2

    def __init__(self, brightness):
        # Windows: the HIDAPI transport loads by bare name, which misses the
        # script folder; prime the loader so its lookup hits the loaded module.
        # A onefile exe unpacks the bundled DLL into sys._MEIPASS.
        here = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        dll = here / "hidapi.dll"
        if dll.exists():
            import ctypes
            import os
            os.add_dll_directory(str(here))
            ctypes.CDLL(str(dll))
        from StreamDeck.DeviceManager import DeviceManager
        from StreamDeck.ImageHelpers import PILHelper
        from StreamDeck.Transport.Transport import TransportError
        self._manager = DeviceManager
        self._native = PILHelper.to_native_key_format
        self._errors = (TransportError, OSError)
        self.brightness = brightness
        self.deck = None
        self.sent = {}
        self.next_try = 0.0

    def connect(self):
        """Open the XL (other Elgato devices, e.g. a pedal, are skipped)."""
        try:
            decks = self._manager().enumerate()
            xl = next((d for d in decks if d.deck_type() == "Stream Deck XL"), None)
            if xl is None:
                xl = next((d for d in decks
                           if d.is_visual() and d.key_count() == COLS * ROWS), None)
            if xl is None:
                return False
            xl.open()
            xl.set_brightness(self.brightness)
        except self._errors:
            return False
        self.deck = xl
        self.sent = {}
        return True

    def _drop(self):
        try:
            self.deck.close()
        except Exception:
            pass
        self.deck = None
        self.next_try = time.monotonic() + self.RETRY_S
        print("deck disconnected; waiting for it to come back")

    def push(self, tiles):
        """tiles: iterable of (key index, 96x96 PIL image)."""
        if self.deck is None:
            if time.monotonic() < self.next_try:
                return
            if not self.connect():
                self.next_try = time.monotonic() + self.RETRY_S
                return
            print("deck reconnected")
        try:
            with self.deck:
                for key, tile in tiles:
                    raw = tile.tobytes()
                    if self.sent.get(key) == raw:
                        continue
                    self.deck.set_key_image(key, self._native(self.deck, tile))
                    self.sent[key] = raw
        except self._errors:
            self._drop()

    def close(self):
        if self.deck is None:
            return
        try:
            with self.deck:
                self.deck.reset()
            self.deck.close()
        except Exception:
            pass
        self.deck = None


# ---------------------------------------------------------------- tray
def tray_icon(busy, size=64):
    """The tray and exe icon: one hex with a dark rim, grey at rest and ember
    while Basalt works, so it reads on light and dark taskbars alike."""
    ss = 4
    img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    c = size * ss / 2

    def hexagon(r):
        return [(c + r * math.cos(math.pi / 3 * k - math.pi / 2),
                 c + r * math.sin(math.pi / 3 * k - math.pi / 2)) for k in range(6)]

    draw.polygon(hexagon(size * ss * 0.5), fill=BG)
    draw.polygon(hexagon(size * ss * 0.38), fill=heat_at(0.64) if busy else TIER_COL[0])
    return img.resize((size, size), Image.LANCZOS)


def status_of(link, state, locked):
    """(deck, basalt) lines for the tray."""
    deck = "connected" if link is not None and link.deck is not None else "waiting"
    if locked:
        return deck, locked
    if state is None:
        return deck, "connecting"
    slots = state.get("slots") or []
    st = (state.get("live") or {}).get("state") or (slots[0].get("state") if slots else None)
    return deck, str(st or "idle").lower()


class Tray:
    """System tray icon: status lines, the Basalt panel link, the API key
    and Quit."""

    def __init__(self, base, stop, feed=None):
        import pystray
        import webbrowser
        self.base = base
        self.stop = stop
        self.feed = feed
        self.key_proc = None
        self.has_key = try_load_key(base) is not None
        self.lines = ["Deck: waiting", "Basalt: connecting"]
        self.busy = False
        self.images = {b: tray_icon(b) for b in (False, True)}
        item = pystray.MenuItem
        self.icon = pystray.Icon(
            "basalt_deck", self.images[False], "Basalt Deck",
            menu=pystray.Menu(
                item(lambda _: self.lines[0], None, enabled=False),
                item(lambda _: self.lines[1], None, enabled=False),
                pystray.Menu.SEPARATOR,
                item("Open Basalt panel", lambda: webbrowser.open(base)),
                item("Set API key...", self.set_key),
                item("Remove API key", self.remove_key, enabled=lambda _: self.has_key),
                pystray.Menu.SEPARATOR,
                item("Quit", self.quit)))

    def set_key(self):
        if self.key_proc is not None and self.key_proc.poll() is None:
            return                              # its window is already open
        self.key_proc = open_key_window(self.base)

        def watch(proc):
            proc.wait()
            self.reload_key()

        threading.Thread(target=watch, args=(self.key_proc,), daemon=True).start()

    def remove_key(self):
        try:
            delete_key(self.base)
        except OSError as e:
            print(f"cannot remove the saved API key: {type(e).__name__}")
        self.reload_key()

    def reload_key(self):
        key = try_load_key(self.base)
        self.has_key = key is not None
        if self.feed is not None:
            self.feed.set_key(key)
        self.icon.update_menu()

    def quit(self):
        self.stop.set()
        self.icon.stop()

    def update(self, deck, basalt, busy):
        self.lines = [f"Deck: {deck}", f"Basalt: {basalt}"]
        if busy != self.busy:
            self.busy = busy
            self.icon.icon = self.images[busy]
        self.icon.title = "Basalt Deck - " + ", ".join(self.lines)
        self.icon.update_menu()
        print(", ".join(self.lines))


def single_instance(name="Local\\basalt_deck"):
    """Hold a named mutex so a second tray copy does not fight over the deck.
    Returns the handle (keep it alive), or None if another copy holds it."""
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:         # ERROR_ALREADY_EXISTS
        return None
    return handle


def log_to_file():
    """A windowed exe has no stdout/stderr; send them to a log so a crash or
    the deck messages can still be read."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    import os
    folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "basalt_deck"
    folder.mkdir(parents=True, exist_ok=True)
    log = open(folder / "basalt_deck.log", "w", buffering=1, encoding="utf-8")
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log


# ---------------------------------------------------------------- main
def run_loop(args, field, feed, link, out, stop, on_status=None):
    """Render until stop is set (or --frames / a one-shot --still is done);
    resets the deck on the way out. on_status(deck, basalt, busy) is called
    at most once a second, when the status changes. Returns frames rendered."""
    saver_h = field.h
    period = 1 / max(0.1, args.fps)
    n = 0
    last, next_status = None, 0.0
    try:
        while not stop.is_set():
            t_start = time.monotonic()
            canvas = Image.new("RGB", (W, H), BG)
            state, locked = feed.snapshot() if feed else (None, False)
            level = activity_of(state) if args.activity is None else args.activity
            emap = (state or {}).get("experts_map")
            if args.activity is not None or (level > 0 and not (emap or {}).get("routed")):
                emap = synth_map(level, field.n)    # a preview, or a model with no rates
            field.feed(emap)
            canvas.paste(field.frame(still=args.still, level=level), (0, 0))
            if args.mode == "strip":
                canvas.paste(render_strip(state, locked), (0, saver_h))
            if args.sheet:
                canvas.save(out / f"canvas_{n:04d}.png")
            tiles = [(r * COLS + c,
                      canvas.crop((c * KEY, r * KEY, (c + 1) * KEY, (r + 1) * KEY)))
                     for r in range(ROWS) for c in range(COLS)]
            if link is not None:
                link.push(tiles)
            else:
                for key, tile in tiles:
                    tile.save(out / f"key_{key // COLS}_{key % COLS}.png")
            if on_status is not None and t_start >= next_status:
                next_status = t_start + 1
                st = (*status_of(link, state, locked), level > 0)
                if st != last:
                    last = st
                    on_status(*st)
            n += 1
            if args.frames and n >= args.frames:
                break
            if args.still and link is None:
                break
            time.sleep(max(0, period - (time.monotonic() - t_start)))
    except KeyboardInterrupt:
        pass
    finally:
        if link is not None:
            link.close()
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="http://127.0.0.1:11435")
    ap.add_argument("--fps", type=float, default=15)
    ap.add_argument("--mode", choices=["strip", "full"], default="full",
                    help="full: hex field on all 32 keys; strip: bottom row shows stats")
    ap.add_argument("--push", action="store_true", help="drive the XL over USB")
    ap.add_argument("--tray", action="store_true",
                    help="run from the system tray (implies --push)")
    ap.add_argument("--out", default="tiles", help="tile directory when not pushing")
    ap.add_argument("--sheet", action="store_true", help="also save full canvas PNGs")
    ap.add_argument("--frames", type=int, default=0, help="render N frames then exit")
    ap.add_argument("--still", action="store_true", help="one frozen frame, no flares")
    ap.add_argument("--brightness", type=int, default=80, help="deck brightness 0-100")
    ap.add_argument("--activity", type=float, default=None,
                    help="fake a load of 0..1 instead of following Basalt")
    ap.add_argument("--set-key", action="store_true",
                    help="open a window to save the Basalt API key, then exit")
    argv = sys.argv[1:]
    if getattr(sys, "frozen", False) and not argv:
        argv = ["--tray"]                       # the exe, double-clicked
    args = ap.parse_args(argv)
    if args.set_key:                            # works while the tray is running
        key_window(args.base)
        return

    mutex = None
    if args.tray:
        args.push = True
        mutex = single_instance()
        if mutex is None:                       # before the log: don't truncate the running copy's
            print("basalt_deck is already running")
            return
        log_to_file()

    saver_h = H if args.mode == "full" else H - STRIP_H
    field = ExpertField(W, saver_h)
    # the feed drives the strip and, in both modes, how lively the field is
    feed = None
    if args.mode == "strip" or args.activity is None:
        feed = StateFeed(args.base)
        feed.start()

    link = None
    if args.push:
        link = DeckLink(args.brightness)
        # the tray waits for the deck (push() retries); the console gives up
        if not link.connect() and not args.tray:
            raise SystemExit("no Stream Deck XL found (is the Elgato app holding it?)")

    out = Path(args.out)
    if link is None or args.sheet:
        out.mkdir(parents=True, exist_ok=True)
    if feed and args.still and link is None:
        # a one-shot render should show real data, so give the feed a moment
        deadline = time.monotonic() + 3
        while feed.snapshot() == (None, False) and time.monotonic() < deadline:
            time.sleep(0.05)

    stop = threading.Event()
    if args.tray:
        # the tray owns the main thread; rendering runs on a worker, and
        # whichever ends first (Quit, or the loop) takes the other down
        tray = Tray(args.base, stop, feed)
        done = {}

        def work():
            try:
                done["n"] = run_loop(args, field, feed, link, out, stop, tray.update)
            finally:
                tray.icon.stop()

        worker = threading.Thread(target=work, name="render")

        def setup(icon):
            icon.visible = True
            worker.start()

        tray.icon.run(setup=setup)
        stop.set()
        if worker.is_alive():
            worker.join()
        n = done.get("n", 0)
    else:
        n = run_loop(args, field, feed, link, out, stop)
    print(f"rendered {n} frames" + (" (pushed to the deck)" if link else f" -> {out}"))


if __name__ == "__main__":
    main()
