# Tarasivka Weather Telegram Mini App

This project gives you a Telegram bot + Telegram Mini App for **Tarasivka, Lviv Oblast, Ukraine**.

What it does:
- merges forecasts from **6 sources**:
  - ECMWF IFS
  - NOAA GFS
  - DWD ICON
  - Meteo-France
  - GEM Canada
  - MET Norway
- shows **ground weather**
- builds a **vertical profile** for **temperature** and **wind** up to **1200 m above ground level**
- includes a **wind direction image**
- has buttons for:
  - next 4 hours
  - next 8 hours
  - next day
  - after tomorrow

## Important reality check

Telegram Mini Apps need a **public HTTPS URL**.

So on Raspberry Pi you can run the app locally, but Telegram itself will only open it if you expose the Pi with HTTPS, for example through:
- your own domain + Nginx + Let's Encrypt
- Cloudflare Tunnel
- ngrok

For browser-only local testing you can still open the app directly on your Pi with:

```bash
http://YOUR_PI_IP:8080/
```

## 1) Create a bot

1. Open `@BotFather` in Telegram
2. Create a bot and copy the token
3. Put the token into `.env`

## 2) Copy project to Raspberry Pi

Example:

```bash
scp -r tarasivka_weather_miniapp pi@raspberrypi.local:/home/pi/
```

Or just copy the folder however you want.

## 3) Install

```bash
cd /home/pi/tarasivka_weather_miniapp
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
nano .env
```

Fill at least these values in `.env`:
- `TELEGRAM_BOT_TOKEN`
- `WEBAPP_BASE_URL`

## 4) Run

```bash
source .venv/bin/activate
python app.py
```

Then open your bot in Telegram and send:

```text
/start
```

You will get the **Give me fucking weather** button.

## 5) Optional systemd service

Copy the service file:

```bash
sudo cp tarasivka-weather-miniapp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable tarasivka-weather-miniapp
sudo systemctl start tarasivka-weather-miniapp
sudo systemctl status tarasivka-weather-miniapp
```

Before using systemd, edit the file paths if your project is not in `/home/pi/tarasivka_weather_miniapp`.

## Project structure

```text
app.py                 FastAPI server
config.py              env/config loader
telegram_bot.py        simple Telegram polling bot using Bot API
weather_service.py     forecast fetching + merging + altitude interpolation
static/index.html      mini app page
static/app.js          frontend logic
static/styles.css      frontend styles
```

## How the weather merge works

- Ground weather is merged from all available sources.
- Vertical weather uses the sources that expose upper-air / pressure-level data.
- The merged value shown in the UI is the **median** across available sources.
- Wind direction is merged using vector averaging, so the direction math behaves sanely.
- The altitude table is reported as **AGL** (above ground level).

## Notes on altitude profile

Open weather models do not always expose every exact height directly. This app uses:
- direct fixed-height variables where available (for example 80 m, 100 m, 120 m, 150 m, 200 m)
- pressure-level geopotential heights + interpolation

That is how it builds the requested profile for:
- 100 m
- 200 m
- 250 m
- 300 m
- 350 m
- 400 m
- 500 m
- 600 m
- 700 m
- 800 m
- 900 m
- 1000 m
- 1100 m
- 1200 m

## Troubleshooting

### The bot runs but the mini app does not open
Check:
- `WEBAPP_BASE_URL` is HTTPS
- the URL is publicly reachable from Telegram
- your Pi firewall / router / tunnel is configured correctly

### The page opens but data fails
Check:
- your Pi has outbound internet access
- Open-Meteo is reachable from the Pi
- `journalctl -u tarasivka-weather-miniapp -f` or the terminal logs for request errors

### The bot does nothing
Check:
- the token is correct
- only one copy of the bot is polling at the same time

## Security note

This app returns only weather for one hard-coded city, so it does not validate Telegram `initData` by default. If you later add user-specific features, auth, or persistent storage, add proper Telegram init-data verification.
