# Pi setup

How the Raspberry Pi 3B is configured to run the bench as a kiosk. The one-time steps are scripted where it was safe to script them (`scripts/setup-pi.sh`, `scripts/_bootcfg.sh`); the rest is listed here so it can be repeated by hand.

## Facts about the system

- Raspberry Pi 3B, 1 GB, imaged with Raspberry Pi Imager (the kernel command line carries a cloud-init `ds=nocloud` entry). Boot files are under `/boot/firmware/`.
- The Docker build image is Debian trixie, chosen so the libraries match the Pi's. Python on the Pi is 3.13.
- Host name `desk-thing`, user `wpurcell`, reached as `deskpi.local` and also by its LAN IP. Wi-Fi regulatory domain is set to GB on the kernel command line.
- The app lives in `~/bench/`: the binary `bench`, `bench.toml`, `start.sh`, the `tests/` directory. Logs and captures go to `~/bench-logs/`.
- Files the app writes next to `bench.toml`: `bench.presets.toml` (servo presets) and `bench.detents.toml` (servo detent positions). The deploy script never overwrites an existing `bench.toml`.

## SSH

Deploys use key-based SSH with a dedicated key, `~/.ssh/id_ed25519_bench`, in batch mode (no prompts). Anything that needs a password, such as the first `sudo` for boot changes, is done by the user in their own terminal; no password goes through a script.

`scripts/setup-pi.sh` installs `/etc/sudoers.d/bench`, which allows exactly these commands without a password: `systemctl restart bench`, `systemctl stop bench`, `systemctl start bench` and `journalctl -u bench *`. That is what lets the deploy script and the Python tests stop and restart the app. Reading the system journal in general still asks for a password.

Run the setup once from the Mac:

```bash
ssh -t pi@deskpi.local 'bash -s' < scripts/setup-pi.sh
```

Group membership matters for the tests: the user needs `dialout` (serial ports), the SPI group and the I2C group. The test scripts print a hint when a device cannot be opened.

## Boot configuration

`scripts/_bootcfg.sh` runs on the Pi. It backs up `cmdline.txt` and `config.txt` with a date suffix, prints the diff and only writes the files when run with `APPLY=1`.

| File | Change | Why |
|---|---|---|
| `cmdline.txt` | Remove `console=serial0,115200` | The serial console would occupy the UART |
| `cmdline.txt` | Remove `video=DSI-1:720x1280@60,rotate=90` | Duplicate; the `rotate=270` entry stays. This option rotates only the text console, not the desktop |
| `config.txt` | Remove a duplicated `dtoverlay=vc4-kms-dsi-ili9881-5inch,...` | Tidy-up |
| `config.txt` | Add `enable_uart=1`, `dtoverlay=miniuart-bt` | Gives the servo the PL011 UART on GPIO14/15; Bluetooth moves to the weaker mini-UART |
| `config.txt` | Add `dtparam=i2c_arm=on`, `dtparam=spi=on` | I2C for the colour sensor, SPI for the radio |

The display overlay line, `dtoverlay=vc4-kms-dsi-ili9881-5inch,swapxy,invy`, was already in `config.txt` and stays. `swapxy,invy` makes the touch coordinates landscape.

A reboot is needed after applying. Without `miniuart-bt` the Pi's serial port is the mini-UART, which is the wrong choice for a 1 Mbaud servo bus; `tests/test_servo.py --loopback` (pin 8 jumpered to pin 10) checks that the UART works at the servo's baud rate.

## Display rotation and touch

Rotation lives in one place: `pi/start.sh` runs `wlr-randr --output DSI-1 --transform 270` inside `cage` and then starts the app. The kernel `video=...rotate=` setting only affects the text console.

With the output rotated 270 degrees, the touch coordinates need a 180 degree flip. `pi/99-bench-touch.rules` sets a libinput calibration matrix of `-1 0 1 0 -1 1` for the Goodix device. `setup-pi.sh` and `deploy.sh` do not install the udev rules (`98-xiao.rules` for `/dev/xiao` and `99-bench-touch.rules`), and the exact steps used on the bench were not recorded. The standard way is:

```bash
scp -i ~/.ssh/id_ed25519_bench pi/98-xiao.rules pi/99-bench-touch.rules pi@deskpi.local:bench/
ssh -t -i ~/.ssh/id_ed25519_bench pi@deskpi.local 'sudo cp ~/bench/9*.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger'
```

## The kiosk service

`pi/bench.service` runs `cage -s -- /home/wpurcell/bench/start.sh` as user `wpurcell` on tty1, in the graphical target, restarting on failure. Points worth knowing:

- `Conflicts=getty@tty1.service`; `setup-pi.sh` also disables that getty.
- `BENCH_CONFIG=/home/wpurcell/bench/bench.toml` tells the app where its config is.
- `WEBKIT_DISABLE_DMABUF_RENDERER=1` is a standard WebKitGTK workaround for rendering problems; the exact reason it was needed here was not recorded.
- `ExecStartPre` reloads the `goodix_ts` driver if no touch device exists: the Goodix controller sometimes fails to probe at boot (I2C error -5).

Useful commands:

```bash
sudo systemctl restart bench          # restart the app
sudo journalctl -u bench -f           # follow its log
vcgencmd get_throttled                # 0x0 is healthy; 0x50005 means under-voltage
```

## Things that went wrong

| Symptom | Cause | Fix |
|---|---|---|
| Screen in portrait, then landscape but upside-down | The kernel `video=...rotate=` option only rotates the text console, not the Wayland desktop | One `wlr-randr --transform 270` in `pi/start.sh` |
| Touch inverted after rotating | Output rotation does not rotate touch input | Libinput matrix `-1 0 1 0 -1 1` via udev |
| Pinch gestures zoomed the UI, taps stopped registering | WebKitGTK ignores `touch-action` and the viewport meta tag | The UI cancels `touchmove` and multi-finger starts in JavaScript; single taps still click |
| No touch after some boots | Goodix probe failed (I2C -5) | `ExecStartPre` reloads `goodix_ts` |
| Under-voltage flags | Supply or cable too weak | Not fixed; see the power notes in the README |
