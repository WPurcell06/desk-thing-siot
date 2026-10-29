# Troubleshooting

Problems met during this project and what fixed them. For the Pi display and touch problems see [Pi setup](pi-setup.md).

## Mac and build

| Problem | Fix |
|---|---|
| `build.sh` says Docker is not running | Start the VM with `colima start` |
| Docker commands never return after the Mac slept for days | Colima's VM hung. Stop the stale `limactl` host-agent and network helper processes, then start Colima again. The cargo cache volumes survive |
| Tauri build fails with an icon error ("not RGBA") | Regenerate the icon as an RGBA PNG |
| Python test script fails on the Mac with `No module named 'tomllib'` | The Mac's system Python is 3.9. Run the scripts on the Pi (Python 3.13) |
| A new page crashes the whole Radio screen on the Pi | A script looked up an element that was not in the page. Check any UI change in the browser mock (`scripts/dev.sh`) and watch the console before deploying |

## SSH and sudo

| Problem | Fix |
|---|---|
| A shell variable holding the `ssh -i key ...` command fails under zsh | Call `ssh -i ~/.ssh/id_ed25519_bench ...` directly or use a function |
| `deskpi.local` suddenly refuses with a host key warning | The host key changed. Remove the old entry with `ssh-keygen -R deskpi.local` |
| `sudo: a password is required` from a script | Only the `bench` service commands are allowed without a password (`/etc/sudoers.d/bench`). Run anything else yourself in a terminal |
| `pkill -f pattern` kills your own SSH session | The pattern matches the SSH command line itself. Use the service (`systemctl stop bench`) or match the exact process name |

## Devices

| Problem | Fix |
|---|---|
| A test says the port is busy, or the XIAO stops answering | One program per device. The app owns `/dev/xiao`, the serial port and SPI. The test scripts stop it first (`sudo -n systemctl stop bench`); if that fails they warn and readings may split between the two |
| `/dev/xiao` is missing | Plug the XIAO into the Pi and install `pi/98-xiao.rules` |
| Flashing the XIAO fails at the stub step | Debian's `esptool` lacks the stub-flasher data, so the script uses `--no-stub` (about 40 seconds) |
| Colour sensor not found | Check VIN pin 1, GND pin 9, SDA pin 3, SCL pin 5; enable `dtparam=i2c_arm=on`; load `i2c-dev`; put the user in the I2C group |
| Servo does not answer | `tests/test_servo.py --loopback` (pin 8 jumpered to pin 10) checks the Pi's UART; `--scan` finds the ID; check the servo supply, the data wire on pin 10, and that the UART is not the mini-UART (`dtoverlay=miniuart-bt`) |
| Servo left powered after a script crashed (a read error once did this) | Run `python3 servo_safe.py`: torque off and torque limit back to 1000 |
| Servo position readings jump near the ends | The potentiometer is unreliable below about 25 and above about 1000; keep moves inside the soft limits in `bench.toml` |
| Pi shows under-voltage (`vcgencmd get_throttled` is not `0x0`) | Use a better supply and cable. Not fixed in this build |

## Radio

| Problem | Fix |
|---|---|
| CC2500 chip check reads 00 or FF | Check 3V3 on pin 17 (never 5 V), the six wires, and that MISO is on pin 21 (4-wire SPI needs it) |
| CC2500 chip check warns that IOCFG2 reads 00, not 29 | Harmless: it only sets what an unused output pin does |
| Signal-strength readout freezes on one value | The receiver left receive mode, usually because its buffer overflowed. The script re-arms it when the state drops out of receive |
| Sniffer finds noise but no frames | Use the raw burst mode with the 812 kHz filter and search at every bit offset; a 16-bit sync word on a guess matches noise |
| The lamp replies but the script prints "nothing heard" | Do not require a perfect preamble: the first bits of a reply are damaged. Match the address bits at any offset and let the CRC check decide (`parse_frames(..., need_preamble=False)`) |
| A light button needs a second tap | Keep `tx_copies = 3` and `verify_tries = 3` in the Pi's `bench.toml` |
| Red crosses in the "Sent" log | The lamp did not report the change after the retries. Check the lamp is in range; this version of the setting was the one that worked, so a large number of failures points at range or interference |
| Old BM5602 module resets itself when receive starts | Unresolved; the module was replaced. Writing 0xFF into its reset-bit register also wrecks it until a power cycle, so never run read-modify-write on a chip that is not answering |

## Radio safety

- Every transmitting script asks you to type `transmit` and sends at about -20 dBm. The app only sends commands after the Arm button has been held for 1.5 seconds.
- The probe and state scripts change the lamp's state as they run. Put it back with the controller afterwards.
