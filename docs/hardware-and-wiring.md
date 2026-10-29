# Hardware and wiring

Pin numbers below are physical pin numbers on the Pi's 40-pin header (pin 1 is the corner nearest the SD card end, odd pins on one row, even on the other). GPIO numbers are given where they matter. The wiring is also recorded in `bench.toml` and in the comments of the test scripts.

## Pi header summary

| Pin | Function | Connected to | Source |
|---|---|---|---|
| 1 | 3V3 | Colour sensor VIN | `tests/test_colour.py` hint |
| 3 | GPIO2, SDA | Colour sensor SDA | same |
| 5 | GPIO3, SCL | Colour sensor SCL | same |
| 8 | GPIO14, TXD | Servo data line, through a series resistor | `tests/test_servo.py` |
| 9 | GND | Colour sensor GND | `tests/test_colour.py` hint |
| 10 | GPIO15, RXD | Servo data line, through a series resistor | `tests/test_servo.py` |
| 17 | 3V3 | CC2500 radio 3v3 | `bench.toml` |
| 19 | GPIO10, SPI0 MOSI | CC2500 MOSI | `bench.toml` |
| 20 | GND | CC2500 GND | `bench.toml` |
| 21 | GPIO9, SPI0 MISO | CC2500 MISO | `bench.toml` |
| 23 | GPIO11, SPI0 SCLK | CC2500 SCL (clock) | `bench.toml` |
| 24 | GPIO8, SPI0 CE0 | CC2500 CSn | `bench.toml` |

The display connects through the DSI ribbon, not the header. The XIAO connects by USB.

## Colour sensor (OPT4048)

I2C bus 1, address 0x44, device ID register reads 0x0821. Four wires (or a STEMMA QT cable): VIN to pin 1 (3V3), GND to pin 9, SDA to pin 3, SCL to pin 5. Needs `dtparam=i2c_arm=on` and the `i2c-dev` module.

## XIAO ESP32S3 Sense, radar and camera

- The XIAO plugs into a Pi USB port. It is a native USB serial device (vendor ID 303a), and `pi/98-xiao.rules` gives it the stable name `/dev/xiao`.
- The Seeed 24 GHz mmWave module sits on the XIAO: radar to XIAO RX = D2, XIAO TX = D3, 256000 baud 8N1, 3.3 V logic (`firmware/xiao/README.md`).
- The camera is the OV3660 on the Sense board. It stays off until the Camera page or `tests/test_camera.py` asks for it.
- The XIAO firmware never starts Wi-Fi or Bluetooth when it runs as the Pi's co-processor.

## Servo (Waveshare SC09)

The SC09 is a 3-wire serial bus servo (Feetech SCS family, potentiometer type): signal, V+ and ground. Bus settings are in `bench.toml`: port `/dev/serial0`, 1,000,000 baud, ID 1.

| Servo side | Connected to |
|---|---|
| Signal (single shared data line) | Pi pin 8 (TXD) and pin 10 (RXD), each through a series resistor, joined at the servo |
| V+ | Separate 5 V supply (readings of 4.9 to 5.2 V were seen) |
| GND | Common with the Pi's ground and the supply |

Because TX and RX share one wire, everything the Pi sends also comes back as an echo, which `tests/scs.py` strips.

The design value for the series resistors is 1 kohm on both pins, to keep any 5 V excursion on the servo line to about 1 mA through the Pi's clamp diodes (the servo's output logic level is not documented). The resistors actually fitted on the bench were not recorded, so check your own build. The test script's hints also mention a 470 uF capacitor across the servo supply and "GND pin 14" from the original plan; whether the final build matches was not recorded.

The UART setup (`enable_uart=1`, `dtoverlay=miniuart-bt`) is in [Pi setup](pi-setup.md). `tests/test_servo.py --loopback` checks the UART with pin 8 jumpered to pin 10 and no servo.

## Radio (TI CC2500 breakout, 247geek)

Four-wire SPI on SPI0, chip select CE0. The breakout has an 8-pin 0.1 inch header labelled, left to right, GND, 3v3, MOSI, SCL, MISO, GD02, GD00, CSn.

| Breakout pin | Pi pin | Pi function |
|---|---|---|
| GND | 20 | Ground |
| 3v3 | 17 | 3V3 only, never 5 V |
| MOSI | 19 | GPIO10 |
| SCL | 23 | GPIO11 (SPI clock) |
| MISO | 21 | GPIO9 |
| CSn | 24 | GPIO8 (CE0) |
| GD02, GD00 | not connected | Status outputs, unused |

The chip reads PARTNUM 0x80 and VERSION 0x03 when wired correctly (`tests/test_cc2500.py`). The board's crystal is assumed to be 26 MHz; the radio sees the remote on the expected frequency, so this is probably right, but it was not read from the crystal itself.

### The module it replaced

A Holtek BM5602-60-1 (BC5602 inside) was wired first, on the same header area, three-wire with data on SDIO:

| Module pad | Pi pin |
|---|---|
| VSS | 20 |
| VDD | 17 (3V3) |
| GIO1 | 21 (MISO) |
| CSN | 24 |
| SCK | 23 |
| GIO2 | 22 (GPIO25, IRQ) |
| SDIO | 19 (MOSI) |

Its receiver reset the whole chip every time it started, and a pad broke during rewiring. See [Radio reverse engineering](radio-reverse-engineering.md). The BM5602 scripts (`test_radio.py`, `halo2_scan.py`, `halo2_sniff.py`, `halo2_rfcheck.py`, `radio_powertest.py`, `bc5602.py`) remain in `tests/` as history; they do not work with the CC2500.

## Display and touch

A 5-inch DSI panel with a Goodix touch controller. The panel is natively portrait (720x1280) and is used as 1280x720 landscape. Rotation and the touch matrix are described in [Pi setup](pi-setup.md).

## Power

- The Pi has reported under-voltage throughout (`vcgencmd get_throttled` returned `0x50005`). The supply or cable was never replaced.
- The servo was given its own supply instead of the Pi's 5 V pin, so its current spikes do not pull the Pi down further.
