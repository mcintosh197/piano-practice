# Piano Practice

https://github.com/user-attachments/assets/6c8045e9-0516-41b3-a5be-8b33a8d15784


A piano practice app that runs in Chrome and talks to a digital piano over USB MIDI. It shows you which key to press next and waits until you play it. It can also light up the keys with an LED strip driven by a Raspberry Pi.

Parts:

| Part | Files | What it does |
|---|---|---|
| Practice app | `piano-practice.html` | Choose a song, see the next keys, play them on your piano. Left and right hand in different colours. |
| Local server | `server.pyw`, `Start Piano Practice.bat` | Serves the app on `http://localhost:8777`, lists the MIDI files in `songs/`, runs the converter. |
| Converter (optional) | `convert.py`, `requirements-converter.txt` | Turns a piano recording (MP3/WAV/FLAC/OGG) into a MIDI file you can practise. |
| LED strip (optional) | `pi/` | A small server on a Raspberry Pi that lights the key to press on a WS2812B strip. |

## Quick start (Windows)

1. Install [Python 3](https://www.python.org/downloads/) (tick "Add to PATH") and Google Chrome.
2. Plug your piano into the PC with a USB cable.
3. Double-click `Start Piano Practice.bat`. It starts the server in the background and opens the app in Chrome.
4. Allow MIDI access when Chrome asks.

To add songs, put `.mid` files in `songs/`. The repo only includes a few out-of-copyright classical pieces.

On Mac or Linux, run `python3 server.pyw` and open `http://localhost:8777/piano-practice.html` in Chrome.

## Converter (optional)

The Converter tab needs its own Python environment in `converter-env/`:

```powershell
python -m venv converter-env
converter-env\Scripts\python.exe -m pip install -r requirements-converter.txt
```

Then download the transcription model. It is 172 MB, too big for GitHub, so it comes from Zenodo:

```powershell
curl.exe -L -o converter-env\model\piano_transcription.pth "https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1"
```

The small clean-up filter (`converter-env/model/cleanup.joblib`) is already in the repo. Restart the server (run `Start Piano Practice.bat` again), then use the Converter tab: upload an MP3, WAV, FLAC or OGG of a piano recording and practise the result. It runs on the CPU, so a long recording can take a while; a progress bar shows how far it is.

## LED strip on a Raspberry Pi (optional)

The app works fully without this. The 💡 LED box is off by default, so nothing tries to reach a Pi. You can add a strip any time later.

Built with a Raspberry Pi 4, a 5 V WS2812B strip (144 LEDs/m) and a separate 5 V 6 A supply.

**Wiring:**

- Strip data (green) goes to Pi **GPIO18**, which is physical **pin 12**.
- Strip ground (white) goes to a Pi **ground** pin, such as **pin 14**.
- Strip 5 V (red) goes to the **supply's +** only. Never connect it to the Pi.
- The supply's − goes to the strip ground.

Notes:

- Unplug both the Pi and the supply before you touch any wires.
- Power-on order: Pi first, then the LED supply.
- The Pi's 3.3 V data signal is on the edge of what the 5 V strip can read. That causes occasional wrong or stuck lights. A 74AHCT125 level shifter on the data wire fixes this.
- Brightness is capped at 30/255 in the code. That keeps the current well within a 6 A supply.

**Pi setup:**

1. Turn off onboard audio, which uses the same PWM hardware: add `dtparam=audio=off` to `/boot/firmware/config.txt` and reboot.
2. Install the library:
   ```bash
   python3 -m venv ~/leds && ~/leds/bin/pip install rpi_ws281x
   ```
3. Copy `pi/ledserver.py` and `pi/keymap.json` to `/home/pi/`.
4. Copy `pi/piano-leds.service` to `/etc/systemd/system/`. Then run:
   ```bash
   sudo systemctl enable --now piano-leds
   ```
5. Test it with `curl http://<pi-address>:8778/health`.

**Key map.** `pi/keymap.json` maps each MIDI note (21 = A0 to 108 = C8) to the LED numbers above that key. It was measured on a Casio CDP-S110, with 2 LEDs per key starting at LED 112. Edit it to match your piano and where the strip sits. `pi/ledtest.py` and `pi/ledclear.py` are small test helpers.

**Point the app at your Pi.** The app talks to `192.168.1.162:8778` by default. To use another address:
1. Open the app in Chrome and press F12 to open the console.
2. Run:
   ```js
   localStorage.setItem('pp.ledHost', 'YOUR-PI-IP:8778')
   ```
3. Reload the page.

Turn the lights on with the 💡 LED box. Press 🔄 to reset them if some get stuck.

## Making your own version

Fork this repo on GitHub, or clone it, and change your copy however you like. Your changes don't affect this repo. To suggest a change back, open a pull request.

## License

MIT. See `LICENSE`.
