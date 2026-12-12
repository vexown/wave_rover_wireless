#!/usr/bin/env python3
"""
Treasure hunt game, operator side, on the ground station.

The kids drive the robot from station to station. When they win at a station, the operator
presses "pass" and the robot's RoArm-M3 arm draws the next digit of the padlock code in the
air. After the last station they know the whole code and can open the padlock.

Usage:   python3 game.py <code>        e.g.  python3 game.py 1538
The code is only given here, never stored, so it can change without touching the repo.

Buttons on the Xbox controller (the same one the kids drive with; it can be read by
controller_tx.py and by this script at the same time):

    hold BACK + press START   pass:   draw the next station's digit
    hold BACK + press GUIDE   redraw: draw the last digit again (e.g. the kids missed it)

What happens on a press, step by step:
  1. Pass takes the next digit of the code and moves the station counter on; redraw takes the
     digit of the station just passed. Either one gets a new request number <seq>.
  2. The request D|<seq>|<digit>|E\n is sent to the robot as a UDP packet every 20 ms for 1 s.
     About 1 packet in 5 towards the robot is lost, so it is sent many times.
  3. The robot's UART bridge passes every copy on to the driver board (wave_rover_pi repo,
     pi_uart_bridge.py). The driver board acts on each <seq> once and asks the arm to draw the
     digit (wave_rover_driver repo); how the arm draws it is in the wave_rover_RoArmM3 repo.

Example with the code 1538:
    pass    -> station 1 of 4, the arm draws 1
    redraw  -> the arm draws 1 again
    pass    -> station 2 of 4, the arm draws 5
    ...
    pass    -> station 4 of 4, the arm draws 8
    pass    -> nothing sent: all 4 digits are drawn

Nothing goes back from the robot, so this script does not know whether the arm drew the
digit. If it did not (e.g. the radio link was down), wait out the lockout and press redraw.

Run by hand over ssh (INSTALL.md §3.6), so its messages are seen in that terminal.
"""

import math
import random
import select
import socket
import struct
import sys
import time

CONTROLLER_DEV = "/dev/input/js0"   # created by the kernel's xpad driver while a controller is connected
ROBOT_ADDR = ("10.5.0.2", 5800)     # robot end of the wfb-ng tunnel; the same port as controller_tx.py, the bridge tells the packets apart

# Button numbers under the kernel's xpad driver, Xbox 360 Wireless Receiver (045e:0719).
# Measured on the ground station 2026-12-12 (pressing each one and reading /dev/input/js0).
BUTTON_BACK = 6
BUTTON_START = 7
BUTTON_GUIDE = 8

# Linux joystick API (linux/joystick.h): 8-byte events, time (u32 ms), value (s16), type (u8), number (u8)
JS_EVENT = struct.Struct("IhBB")
JS_EVENT_BUTTON = 0x01
JS_EVENT_INIT = 0x80  # flag on the events that report the starting state

# How each request is repeated. Measured 2026-12-05 (SETUP_LOG.md): while the robot sends video,
# ~21% of tunnel packets towards the robot are lost, at most 3 in a row. 50 copies 20 ms apart
# (the controller frames' rate) are a pragmatic choice far beyond that.
REPEAT_INTERVAL = 0.02  # s
REPEAT_TIME = 1.0       # s

# Presses are ignored for this long after a request. While the arm draws it refuses new
# drawings, so a second pass during that time would move the counter on and the kids would
# never see that digit. The longest drawing measured is 14.2 s (digit 8; digits 0-9 took
# 7.3-14.2 s, RoArm glyph test 2026-12-12), plus the arm's move to the start of the digit,
# which is longer when it starts from further away. 20 s is a pragmatic margin over that.
LOCKOUT_TIME = 20.0     # s

# The driver board reads <seq> as an unsigned int and the bridge accepts up to 9 digits
SEQ_LIMIT = 10 ** 9


def parse_code(args):
    """The padlock code from the command line: digits only, e.g. 1538."""
    if len(args) != 1 or not args[0].isascii() or not args[0].isdigit():
        sys.exit("usage: game.py <code>   (digits only, e.g. game.py 1538)")
    return args[0]


class Game:
    """The station counter, the request being sent and the lockout."""

    def __init__(self, code):
        self.code = code
        self.stations_done = 0
        # Random first <seq>: the driver board remembers the last <seq> it acted on, so after a
        # restart of this script counting from 1 again could repeat it and the press would be ignored
        self.seq = random.randrange(SEQ_LIMIT)
        self.packet = None          # request being repeated, or None
        self.repeat_until = 0.0     # time.monotonic() when its repeating ends
        self.next_send = 0.0        # time.monotonic() when the next copy is due
        self.locked_until = 0.0     # time.monotonic() until which presses are ignored

    def press(self, action):
        """Handle a pass or redraw press: pick the digit and start sending it."""
        now = time.monotonic()
        if now < self.locked_until:
            print(f"{action} ignored: the arm may still be drawing ({math.ceil(self.locked_until - now)} s left)", flush=True)
            return

        if action == "pass":
            if self.stations_done == len(self.code):
                print(f"pass ignored: all {len(self.code)} digits are drawn", flush=True)
                return
            self.stations_done += 1
        elif self.stations_done == 0:
            print("redraw ignored: no station passed yet", flush=True)
            return

        digit = self.code[self.stations_done - 1]
        self.seq = (self.seq + 1) % SEQ_LIMIT
        self.packet = f"D|{self.seq}|{digit}|E\n".encode()
        self.repeat_until = now + REPEAT_TIME
        self.next_send = now
        self.locked_until = now + LOCKOUT_TIME
        print(f"{action}: station {self.stations_done} of {len(self.code)}, drawing {digit} (request {self.seq})", flush=True)

    def timeout(self):
        """Seconds until the next copy is due, or None while nothing is being sent."""
        if self.packet is None:
            return None
        return max(0.0, self.next_send - time.monotonic())

    def send_due(self, sock):
        """Send the next copy of the request when it is due; stop after REPEAT_TIME."""
        now = time.monotonic()
        if self.packet is None or now < self.next_send:
            return
        if now >= self.repeat_until:
            self.packet = None
            return
        try:
            sock.sendto(self.packet, ROBOT_ADDR)
        except OSError as e:  # e.g. the tunnel interface is down; the next copy tries again
            print(f"send failed: {e}", flush=True)
        self.next_send += REPEAT_INTERVAL


def run_controller(js, sock, game):
    """
    Read the controller until it goes away (read raises OSError):
      1. Wait for a button event, or for the next copy of a request to be due.
      2. Keep track of whether BACK is held.
      3. START or GUIDE pressed while BACK is held -> pass or redraw.
      4. Send the request's next copy when it is due.
    """
    is_back_held = False
    while True:
        ready, _, _ = select.select([js], [], [], game.timeout())
        if ready:  # the device delivers whole 8-byte events
            _, value, etype, number = JS_EVENT.unpack(js.read(JS_EVENT.size))
            # Starting-state events (JS_EVENT_INIT) only update BACK, so a button already held
            # when the controller connects does not count as a press
            if etype & JS_EVENT_BUTTON:
                if number == BUTTON_BACK:
                    is_back_held = value == 1
                elif value == 1 and is_back_held and not etype & JS_EVENT_INIT:
                    if number == BUTTON_START: game.press("pass")
                    elif number == BUTTON_GUIDE: game.press("redraw")
        game.send_due(sock)


def main():
    game = Game(parse_code(sys.argv[1:]))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"game: code {game.code} ({len(game.code)} stations), requests to {ROBOT_ADDR[0]}:{ROBOT_ADDR[1]}", flush=True)
    print("hold BACK + press START = pass, hold BACK + press GUIDE = redraw", flush=True)

    is_waiting_printed = False
    while True:
        try:
            with open(CONTROLLER_DEV, "rb", buffering=0) as js:
                print("controller connected", flush=True)
                is_waiting_printed = False
                run_controller(js, sock, game)
        except FileNotFoundError:  # no js0: receiver unplugged, or no controller connected
            if not is_waiting_printed:
                print("waiting for the controller", flush=True)
                is_waiting_printed = True
            time.sleep(1)
        except OSError as e:
            print(f"controller gone: {e}", flush=True)
            time.sleep(1)


if __name__ == "__main__":
    main()
