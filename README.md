# LAN Remote Desktop

**A minimal, no-install remote desktop for your local network (and Tailscale): run one Python file on a Windows PC, open the printed URL from any phone or laptop browser, type the PIN — and you see and control the screen.** No APK, no cloud, no account.

Single-file server (`escritorio_local.py`, ~350 lines) plus one HTML client (`cliente.html`).

## How it works

- **Screen streaming:** `Pillow.ImageGrab` captures the screen, downsizes it (`--ancho`) and serves it as MJPEG/JPEG frames at a configurable frame rate and quality.
- **Remote input:** the browser sends normalized pointer coordinates, button, wheel and key events; the server injects them with the Win32 `SendInput` API through `ctypes` (absolute mouse, scancode-correct keyboard, extended keys, Unicode text).
- **Touch-first client:** mouse emulation by touch, on-screen keys/shortcuts (Win, Alt-Tab, volume), pinch-free layout that works on a phone.
- **Security model:** *PIN required* on every request (random 4-digit by default, or `--pin`), and requests are accepted **only from private/LAN and Tailscale (100.64.0.0/10) addresses** — public IPs get rejected. It is meant for trusted networks; put it behind your VPN, do not port-forward it.

## Run

```powershell
pip install pillow
python escritorio_local.py --puerto 8765 --pin 4821 --fps 15 --ancho 1280 --calidad 60
# open the printed http://<lan-ip>:8765 on your phone and enter the PIN
```

## Why it exists

Built to control a living-room PC (see [games-vault-launcher](https://github.com/Noobkiller89/games-vault-launcher)) from a phone without installing anything.

## License

MIT — see [LICENSE](LICENSE).
