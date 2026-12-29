# Basalt Deck

Your local LLM's activity, live on an Elgato Stream Deck XL.

[![Stream Deck XL with hexagons lighting up across all 32 keys](docs/demo.webp)](docs/demo.mp4)

*Click for the full-quality video. The camera shifts the colours: on the deck itself, quiet cells are grey rather than blue.*

Basalt Deck turns the 32 keys into one picture: the EXPERTS map from the web panel of Basalt, a local LLM server. Each hexagon is a group of the model's experts, and it glows from dark red through orange to gold the more it is being used.

- **While Basalt works**, cells heat up, spark and ripple with the live expert lookup rates.
- **When it is idle**, the deck holds one still grey image.
- **It runs from the system tray**, showing deck and Basalt status, and picks the deck up again after an unplug.
- **It is display only.** Pressing the keys does nothing.

## Requirements

- Windows, with Python 3 and its `py` launcher
- An Elgato Stream Deck XL, with the Elgato Stream Deck app closed (only one program can hold the deck)
- A running Basalt server, by default at `http://127.0.0.1:11435`

## Getting started

Set everything up and start it in a console (Ctrl-C stops it):

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
```

Or build a single exe that runs from the tray and needs no Python afterwards:

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
.\dist\basalt_deck.exe
```

## API key

If your Basalt server requires a key, the tray status says `API key needed`. Right-click the tray icon and choose **Set API key...**. From a console, use:

```powershell
.\deckvenv\Scripts\python.exe basalt_deck.py --set-key
```

The key is stored encrypted in Windows Credential Manager, never in a file, and is only sent to the server it was saved for. Other programs running under your Windows account can still read it, as with any saved credential.

## Options

Run these with `.\deckvenv\Scripts\python.exe basalt_deck.py`, or pass them to the exe.

| Option | What it does |
| --- | --- |
| `--push` | Drive the deck from a console |
| `--tray` | Drive the deck from the system tray (the exe's default) |
| `--base URL` | Use a Basalt server at another address |
| `--mode strip` | Use the bottom row for model, speed and context figures |
| `--brightness 80` | Deck brightness, 0 to 100 |
| `--fps 15` | Frames per second |
| `--activity 0..1` | Preview the animation with made-up activity |
| `--set-key` | Save the Basalt API key |

When you pass options to the exe, include `--tray`, for example `basalt_deck.exe --tray --brightness 50`.

No deck to hand? This writes the picture to `tiles\` instead:

```powershell
.\deckvenv\Scripts\python.exe basalt_deck.py --activity 1 --frames 20 --sheet
```

## Troubleshooting

- **The deck stays blank:** close the Elgato Stream Deck app, which may be holding the deck.
- **The map stays grey:** check the tray status. `connecting` means Basalt can't be reached; `API key needed` or `API key rejected` means the key needs setting.
- **Anything else:** the tray log is at `%LOCALAPPDATA%\basalt_deck\basalt_deck.log`. It is overwritten at each start.

## How it works

`basalt_deck.py` reads Basalt's live state stream, draws one 768 x 384 image per frame, cuts it into 32 key images and sends only the changed ones over USB. See [CLAUDE.md](CLAUDE.md) for the internals.

## License

[MIT](LICENSE). This is an independent project, not affiliated with Elgato.
