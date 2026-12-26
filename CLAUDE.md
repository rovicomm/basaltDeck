# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A single-script daemon, `basalt_deck.py`, that renders the Basalt panel onto an Elgato Stream Deck XL (8x4 keys, 96 px each, one 768x384 canvas). It is a PIL port of the EXPERTS hex map in Basalt's web panel (`serve/web/app.js` in the Basalt install at `C:\basalt\basalt-v0.7.3-windows-x64`, not in this folder), driven by the server's live `experts_map` data, plus an optional text strip. There is no test suite, linter, or package manifest here.

## Commands

Everything runs from the venv at `deckvenv\` (Python 3.13; deps are `pillow`, `streamdeck` and `pystray`, the last only for `--tray`; `build.ps1` adds `pyinstaller`).

```powershell
# Full bootstrap: creates the venv, installs deps, fetches hidapi.dll, then runs the daemon in the foreground
powershell -ExecutionPolicy Bypass -File setup.ps1

# Drive the deck over USB (Ctrl-C stops it and resets the deck)
.\deckvenv\Scripts\python.exe basalt_deck.py --push

# Preview the busy map with faked lookup rates, without waiting for the LLM (0 = idle, 1 = flat out)
.\deckvenv\Scripts\python.exe basalt_deck.py --push --activity 1

# Render without hardware: one frozen frame as 32 key PNGs plus the full canvas in tiles\
.\deckvenv\Scripts\python.exe basalt_deck.py --still --sheet

# Render N animated frames to disk, then exit
.\deckvenv\Scripts\python.exe basalt_deck.py --frames 20 --sheet

# Drive the deck from the system tray instead of a console (implies --push)
.\deckvenv\Scripts\python.exe basalt_deck.py --tray

# Enter the Basalt API key for --base in a small window (also in the tray menu)
.\deckvenv\Scripts\python.exe basalt_deck.py --set-key

# Build dist\basalt_deck.exe: one windowed onefile exe with hidapi.dll inside (runs setup.ps1 -NoRun first)
powershell -ExecutionPolicy Bypass -File build.ps1
```

The exe started with no arguments runs as `--tray`; with arguments it takes them as given (it has no console, so `--help` and errors are not shown). In tray mode stdout/stderr go to `%LOCALAPPDATA%\basalt_deck\basalt_deck.log`, overwritten each launch.

Without `--push`, tiles go to `--out` (default `tiles\`) as `key_{row}_{col}.png`, overwritten each frame; `--sheet` adds `canvas_NNNN.png`. This is the way to check rendering changes without a deck attached. The default `--mode full` gives the map all 32 keys; `--mode strip` reserves the bottom row for the stats strip. Both modes read the Basalt feed, since it supplies the map data.

## Architecture

The main loop composes one 768x384 canvas per frame, then crops it into 32 tiles (key index = `row * 8 + col`) and either pushes each to the deck or saves it.

- `ExpertField` — the hex map, a port of `actFeed`/`actFrame` in Basalt's `app.js`; keep its constants (heat ramp `HEAT`, tier colours, time constants, percentile scale) in step with that file. `_build(n)` lays out one hex per map cell as the largest grid that fits (576 cells become 32x18, four hex columns per key). `feed(emap)` takes the state's `experts_map` (`tier`, `routed` lookups/s, `recent` per cell) and sets the heat scale from the 30th to the 97th percentile of the rates. `frame(still, level)` moves each cell's heat toward its target (fast up, slow down), fires sparks at each cell's own rate, spills glow onto neighbours and draws ripples from the busiest cells. It draws at `SUPERSAMPLE`x and downscales.
- **Idle must be still and have no orange**: at `level` 0 the targets are forced to 0 whatever the server still reports, and once the heat has cooled one cached grey frame (`idle_img`) is returned, so no keys are re-sent. Don't add idle animation or ember accents to the map.
- `activity_of(state)` — the level, from `slots[].state` (`idle`, `prefill`, `decoding`, `preempted`): 0 when idle, `PREFILL_LEVEL` during prefill, 0.35..1 while decoding. `synth_map(level)` fakes lookup rates for `--activity X` previews and for models whose map has no `routed` rates.
- `render_strip()` — the bottom key row in the optional `strip` mode (off by default): model and version, engine state with tokens/s (live while generating, otherwise the last request's), and context use with a fill bar. Text uses the built-in 5x7 bitmap font `_FONT` (upper-case only; characters missing from the table render as `-`), so new characters need a glyph added.
- `StateFeed` — daemon thread reading SSE from `{--base}/api/state/stream`, keeping the latest `event: state` JSON payload (fields used: `experts_map`, `engine.model/version/context`, `live.state/tok_s`, `slots[0].state/tok_s/ctx_used/n_ctx`, `requests[0].decode_tok_s`). It reconnects forever; the strip shows "CONNECTING" when a connect fails and "LOCKED" on 401 (`locked` is then the reason, `API key needed` or `API key rejected`, which the tray shows). It sends the saved key as an unredirected `Authorization: Bearer` header; `set_key()` cuts the retry wait short. The default `--base` is a Basalt server on the same machine, `http://127.0.0.1:11435`; pass `--base` for one elsewhere.
- `load_key`/`save_key`/`delete_key` — the Basalt API key in Windows Credential Manager (ctypes on advapi32), one entry per server (`basalt_deck:{base}`) so a key never goes to a different `--base`. Never print, log, or write the key to a file, and don't add an option that takes it on the command line. The tray's "Set API key..." runs `--set-key` (`key_window()`, tkinter) as a separate process, because tkinter and pystray each want a main thread; the child saves the key itself and the tray re-reads it when the child exits.
- `DeckLink` — the USB side of `--push` (see Gotchas). `--push --still` holds the frozen frame on the deck until Ctrl-C.
- `run_loop()` — the per-frame loop, run straight from `main()` in console mode. Under `--tray` it runs on a `render` worker thread while `Tray` (pystray, imported lazily) owns the main thread; Quit sets the `stop` event and the worker resets the deck on its way out, and if the worker ends first it stops the tray. The tray shows deck and Basalt status (`status_of()`, pushed at most once a second, only on change), and `tray_icon()` (also the exe icon) turns ember only while Basalt works. `--tray` holds a named mutex (`single_instance()`) so a second copy exits instead of fighting over the deck, and it waits for the deck rather than exiting when none is found.

## Gotchas

- **hidapi.dll**: the `streamdeck` library's transport loads `hidapi.dll` by bare name via ctypes, which does not search the script folder. `basalt_deck.py` preloads the copy next to the script before importing `StreamDeck`; keep that import lazy and after the preload. `setup.ps1` gets the DLL from an Elgato install or the libusb/hidapi GitHub release.
- **Key image format**: the XL expects 96x96 JPEG, flipped on both axes, so tiles must go through `PILHelper.to_native_key_format(deck, tile)` before `set_key_image`; raw RGB bytes show garbage.
- **Device selection**: an Elgato pedal is attached to the same machine, so `DeckLink.connect()` picks the deck by `deck_type() == "Stream Deck XL"`, never `decks[0]`. The Elgato Stream Deck app must not be holding the device.
- **Reconnects**: `DeckLink.push()` swallows transport errors, drops the deck and retries every 2 s, so the render loop never dies on an unplug. It also caches each key's last raw bytes and skips unchanged keys; clear `sent` whenever the deck is reopened.
- **Frozen exe**: PyInstaller unpacks `hidapi.dll` into `sys._MEIPASS`, which is where `DeckLink` preloads it from when frozen. pystray picks its backend by dynamic import, so `build.ps1` passes `--hidden-import pystray._win32`; drop it and the exe fails at tray start. `--noconsole` leaves `sys.stdout`/`stderr` as `None`, which is why `--tray` calls `log_to_file()` (after the mutex check, so a refused second copy doesn't truncate the running copy's log).
- **wheelhouse\\**: offline fallback for `setup.ps1`, but its Pillow wheels are cp312 (one of them Linux) while the venv is Python 3.13, so the offline install only covers `streamdeck`.
- **Public repo**: this is pushed to a public GitHub repo, so keep LAN addresses, usernames and local user paths out of tracked files.
