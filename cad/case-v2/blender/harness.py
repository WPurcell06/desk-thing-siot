"""Wiring harness for Desk Hub case v2: every wire, its connectors and its route, in assembly mm
(x = back, y = long axis with the camera end at -Y, z = up).  Writes harness.json for build_scene.py.

Everything here is derived from positions measured in the Fusion assembly (Pi header pins, XIAO USB-C and camera
FPC connector, OPT4048 STEMMA socket, servo, Pi USB port).  Sizes marked ASSUMED are typical part sizes, pending
the datasheet pass.  Pin numbers are Raspberry Pi physical header pins.
"""
import json, os

# ---- typical part sizes (mm), ASSUMED until the datasheet pass
DUPONT = dict(w=2.54, l=14.0)      # single female Dupont housing
WIRE_D = 1.1                       # 28 AWG jumper (Adafruit 1954/1957)
QT_WIRE_D = 0.9                    # STEMMA QT cable conductor
USB_D = 3.5                        # USB 2.0 cable
SUPPLY_D = 3.2                     # 2-core 5 V lead for the servo

# ---- Raspberry Pi 3B+ 40-pin header in this assembly (measured: pin rows z -23.0 (odd) / -25.5 (even),
#      pin 1 at y 35.1 at the SD-card end, pitch 2.54 toward -Y; header plastic top at x 15.1, Dupont housing top x 29.1)
HDR_BASE_X, HDR_TOP_X = 15.1, 15.1 + DUPONT['l']


def pin(n):
    k = (n - 1) // 2
    return (HDR_TOP_X, round(35.1 - 2.54 * k, 2), -23.0 if n % 2 else -25.5)


def into_header(n, via_x=33.0):
    """Last waypoints of a wire that plugs into header pin n from above (+X)."""
    x, y, z = pin(n)
    return [(via_x, y, z - 4.0 if z < -24 else z - 3.0), (x + 2.5, y, z), (x, y, z)]


wires = []
housings = []            # (centre, axis, length, width) boxes for Dupont / JST / multi-pin housings
parts = []               # small loose parts: resistors, capacitor, splice


def wire(name, color, pts, d=WIRE_D, group=''):
    wires.append(dict(name=name, color=color, d=d, pts=[list(map(float, p)) for p in pts], group=group))


def housing_on_pin(n):
    x, y, z = pin(n)
    housings.append(dict(c=[HDR_BASE_X + DUPONT['l'] / 2, y, z], axis='x', l=DUPONT['l'], w=DUPONT['w'], color='black'))


# ------------------------------------------------------------------ 1  OPT4048 light sensor (STEMMA QT, 150 mm, JST SH -> 4 Dupont sockets)
# JST SH socket on the board (measured): x 19..25, y 38..43, z -41.1..-38.2, opening toward -Y.  Plug body ASSUMED 6.0 x 4.2 x 2.9.
housings.append(dict(c=[22.0, 36.0, -39.65], axis='y', l=4.2, w=6.0, h=2.9, color='white'))
for i, (n, col) in enumerate(((1, 'red'), (3, 'blue'), (5, 'yellow'), (9, 'black'))):
    x0 = 20.5 + i * 1.0
    wire('OPT4048_pin%d' % n, col, [(x0, 33.9, -39.65), (x0, 33.5, -37.2), (x0 + 1.0, 32.0, -35.4), (26 + i, 29.0, -34.6), (30 + i * 0.5, 26.0, -34.0), (33.0, pin(n)[1] + 1.5, -32.0)]
         + into_header(n), d=QT_WIRE_D, group='OPT4048 STEMMA QT')
    housing_on_pin(n)

# ------------------------------------------------------------------ 2  Servo: lead to a splice; 5 V from the Pi's lower-back USB-A port (one external cable for the whole hub),
#                                       signal to pins 8 + 10 through 1 k resistors, ground to pin 14
J = (28.0, -50.0, -36.5)                                   # splice / connector point (heat-shrink), above the bottom slot
SERVO_EXIT = (13.4, -54.1, -30.5)                          # ASSUMED low on the servo's back face (servo moved 9.9 mm toward the drum: 11 mm clear of the Pi USB block)
for i, col in enumerate(('black', 'red', 'white')):
    dz = (i - 1) * 1.2
    wire('Servo_lead_%s' % col, col, [(SERVO_EXIT[0], SERVO_EXIT[1], SERVO_EXIT[2] + dz), (13.4, -52.6, -35.5 + dz), (18, -51.6, -38 + dz),
                                       (23, -50.8, -37.5 + dz), (J[0] - 1.5, J[1], J[2] + dz)], group='Servo lead')
housings.append(dict(c=[J[0] + 1.0, J[1], J[2]], axis='x', l=8.0, w=7.6, h=2.6, color='black'))     # 3-pin servo connector
# servo 5 V from the Pi's lower-back USB-A port (x 23.9, z -19): a cut-down USB-A cable, red + black only, data wires unused.
# The plug passes beside the servo (0.5 mm) and ends 1.7 mm before the bracket plate; the cable turns out and back to the splice.
housings.append(dict(c=[23.9, -54.5, -19.0], axis='y', l=22.0, w=6.0, h=12.0, color='black', note='USB-A plug (lower-back port, servo 5 V)', w_axis='x'))
wire('Servo_5V_from_Pi_USB', 'grey', [(23.9, -65.5, -19.0), (25.8, -68.2, -21.5), (27.6, -66.0, -27.0), (27.4, -60.0, -30.5),
                                      (29.5, -50.5, -31.5), (J[0] + 5.0, J[1], J[2])], d=SUPPLY_D, group='Servo 5 V supply')
parts.append(dict(kind='cap', c=[31.5, -56.0, -38.5], axis='z', d=8.0, l=11.5, color='black'))       # 470 uF 16 V (Panasonic FR, 8 x 11.5)
for n, col in ((8, 'white'), (10, 'white'), (14, 'black')):
    y_p = pin(n)[1]
    wire('Servo_to_pin%d' % n, col, [(J[0] + 3.0, J[1] + 1.0, J[2] + 1.0), (31.0, -47.0, -35.0), (31.0, -40.0, -36.0), (31.0, -37.0, -39.6), (31.0, -20.0, -39.6), (32.0, y_p - 4.0, -31.0)] + into_header(n, via_x=32.0),
         group='Servo signal')
    housing_on_pin(n)
    if n in (8, 10):
        parts.append(dict(kind='resistor', c=[31.6, -28.0 + (n - 8) * 1.2, -33.4], axis='y', d=1.8, l=3.3, color='beige'))

# ------------------------------------------------------------------ 3  CC2500 radio on the back plate (pocket centre y -30, z -24); 8-pin header pointing +Y at y -15
CC = dict(x=37.2, y_pins=-16.6, z=-24.0)   # real breakout: header edge at y -16.6, pins to -10.6
cc_map = [('GND', 20, 'black'), ('3v3', 17, 'red'), ('MOSI', 19, 'blue'), ('SCL', 23, 'yellow'), ('MISO', 21, 'green'),
          ('GD02', None, None), ('GD00', None, None), ('CSn', 24, 'orange')]
for i, (lab, n, col) in enumerate(cc_map):
    zc = CC['z'] + (i - 3.5) * 2.54
    housings.append(dict(c=[CC['x'], CC['y_pins'] + 7.0, zc], axis='y', l=DUPONT['l'], w=DUPONT['w'], color='black')) if n else None
    if n:
        wire('CC2500_%s_pin%d' % (lab, n), col, [(CC['x'], CC['y_pins'] + 14.0, zc), (CC['x'] - 0.5, CC['y_pins'] + 18.0, zc),
                                                 (34.0, pin(n)[1] - 3.0, -29.0)] + into_header(n), group='CC2500 SPI')
        housing_on_pin(n)

# ------------------------------------------------------------------ 4  Dial: PEC11R-4215F behind the front wall at the TOP RIGHT of the control block (Car Thing layout),
#      axis -X at (y -89.25, z 28.5). Datasheet pin rows: A-C-B (2.5 pitch) 7.5 above the axis, switch pins (5.0 apart) 7.0 below.
#      Body x -2.3..4.2, pin tips x 7.9. Wires soldered + heat-shrink, then straight up and back over the top of the stack to the header.
ENC = dict(y=-78.0, z=13.0, x_tip=13.9)   # encoder set back 6 mm on a shelf (pin tips 7.9 -> 13.9)   # dial overhangs the display glass's black border (Car Thing)
enc_pins = [('A', -2.5, 7.5, 29, 'green'), ('C', 0.0, 7.5, 30, 'black'), ('B', 2.5, 7.5, 31, 'blue'),
            ('SW1', -2.5, -7.0, 33, 'yellow'), ('SW2', 2.5, -7.0, 34, 'black')]
for lab, dy, dz, n, col in enc_pins:
    yp, zp = ENC['y'] + dy, ENC['z'] + dz
    parts.append(dict(kind='heatshrink', c=[ENC['x_tip'] + 0.6, yp, zp], axis='x', d=1.8, l=3.5, color='black'))
    wire('Encoder_%s_pin%d' % (lab, n), col, [(ENC['x_tip'] - 1.0, yp, zp), (ENC['x_tip'] + 1.0, yp, zp), (ENC['x_tip'] + 1.9, yp, zp + 2.0), (ENC['x_tip'] + 1.9, yp, 38.5 + dy * 0.2),
                                             (17.5, ENC['y'] + dy * 0.3, 40.3), (31.0, ENC['y'] + dy * 0.3, 40.3), (33.5, -70.0, 39.5), (33.0, -30.0, 25.0), (34.0, -8.0, 4.0), (34.0, pin(n)[1] + 1.0, -14.0)]
         + into_header(n), group='Dial (encoder)')
    housing_on_pin(n)

# ------------------------------------------------------------------ 5  Keys: B3F switches (installed from below through the key hole, before the TPU key),
#      4 pins up through the pocket roof (6.5 x 4.5 grid around x 12.3), pin tops z -34.8; signal soldered on the +X pin, ground chained on the -X pins
KX = 12.3
KEYS = [(-30.0, 36, 'green'), (-13.5, 37, 'red'), (3.0, 38, 'blue'), (19.5, 40, 'purple')]   # square, circle, cross, triangle
for yk, n, col in KEYS:
    wire('Key_y%.0f_pin%d' % (yk, n), col, [(KX + 3.25, yk + 2.25, -37.0), (KX + 3.6, yk + 2.25, -33.8), (19.0, yk + 1.0, -33.2), (26.0, pin(n)[1] - 2.0, -32.5)]
         + into_header(n), group='Keys')
    housing_on_pin(n)
wire('Keys_GND_chain_pin39', 'black', [(KX - 3.25, -32.25, -37.0), (KX - 3.4, -30.5, -33.9), (KX - 3.4, -15.75, -33.9), (KX - 3.4, 0.75, -33.9),
                                       (KX - 3.4, 17.25, -33.9), (KX - 1.0, 21.0, -33.5), (20.0, pin(39)[1] + 6.0, -33.0)] + into_header(39), group='Keys')
housing_on_pin(39)

SDZ = 1.0     # stack 1 mm above the original: ~2.8 mm over the drum; the USB-C cable bends back through a pocket in the top wall
SDX = -1.89   # XIAO + Sense sit 1.89 mm further forward than the Seeed CAD (stack 20.21 mm radar front to microSD top, from the TK1+TK6 stack)
# ------------------------------------------------------------------ 6  USB data: XIAO USB-C (top end of the spun stack, opening at z 29.3) -> Pi upper USB-A port (x 13.9, z -0.65)
#      right-angle USB-C plug (cable leaves toward +Y), straight USB-A plug
housings.append(dict(c=[13.1 + SDX, -96.4, 15.3 + SDZ + 10.0], axis='z', l=20.0, w=12.0, h=7.0, color='white', note='USB-C straight plug (user cable, 20 mm body)'))
housings.append(dict(c=[23.9, -54.5, -0.65], axis='y', l=22.0, w=6.0, h=12.0, color='white', note='USB-A plug (right-hand upper port)', w_axis='x'))
wire('USB_XIAO_to_Pi', 'white', [(13.1 + SDX, -96.4, 15.3 + SDZ + 20.0), (13.1 + SDX, -96.4, 15.3 + SDZ + 22.0), (11.6, -96.4, 41.0), (12.9, -96.4, 42.5), (14.8, -96.4, 41.4), (16.6, -96.4, 40.6), (27.0, -96.4, 40.6), (31.5, -96.4, 40.6),   # bends back under the top wall, 2 clips
                                 (34.0, -89.0, 39.5), (34.0, -76.0, 28.0), (32.0, -68.0, 10.0), (26.5, -66.0, 1.5), (23.9, -65.5, -0.65)], d=USB_D, group='USB data')

# ------------------------------------------------------------------ 7  Pi power: right-angle micro-USB up through the top slot, cable in the groove to the rear
housings.append(dict(c=[13.5, 33.0, 36.5], axis='z', l=14.0, w=7.0, h=4.6, color='black', note='micro-USB right-angle plug', w_axis='y'))
wire('Pi_power_microUSB', 'black', [(14.5, 33.0, 41.5), (16.5, 33.0, 44.5), (19.5, 33.0, 47.4), (38.4, 33.0, 47.4), (46.0, 33.0, 47.4),
                                    (55.0, 33.0, 42.0), (62.0, 33.0, 20.0)], d=3.0, group='Pi power')   # rides in the 5.4 mm Dual Lock gap, between the strips

# ------------------------------------------------------------------ 8  Camera FFC: XIAO Sense FPC connector (JUSHUO AFC01-S24FCA, lower end of the
#      Sense board, x 16.2..18.2, z -7.4..-1.4). Its slot faces UP (+Z): the stock camera ribbon leaves upward (original Seeed CAD).
#      So the extension ribbon leaves the connector upward, is creased flat 180 deg over the connector top (under the microSD shell
#      at z 1.8), runs back down behind the connector, then wraps over the back of the drum onto the joining board's back connector.
ffc = dict(name='Camera_FFC', color='amber', width=12.0, t=0.2, y=-96.4,
           pts=[(17.2 + SDX, -3.0 + SDZ), (17.2 + SDX, -0.9 + SDZ), (17.5 + SDX, 0.1 + SDZ), (18.4 + SDX, 0.1 + SDZ), (18.7 + SDX, -0.9 + SDZ), (18.8 + SDX, -7.8 + SDZ), (19.8 + SDX / 2, -9.6 + SDZ / 2), (22.0, -10.4),
                (23.1, -12.0), (24.4, -14.4), (23.9, -15.0), (25.9, -17.0), (27.8, -19.2), (29.1, -21.2), (29.3, -22.0), (28.6, -22.5), (26.9, -22.5)])   # in through the lid slot (50 deg), down the inside, U-turn into the back connector

out = dict(wires=wires, housings=housings, parts=parts, ffc=ffc,
           header_pins_used=sorted({int(w['name'].split('pin')[-1]) for w in wires if 'pin' in w['name'].split('_')[-1]}))
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'harness.json'), 'w'), indent=1)
print('wires', len(wires), 'housings', len(housings), 'parts', len(parts), 'pins', out['header_pins_used'])
