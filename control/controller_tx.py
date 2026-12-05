#!/usr/bin/env python3
"""
Xbox 360 controller on the ground station -> robot, over the wfb-ng IP tunnel.

Reads the controller from /dev/input/js0 and sends its state as one UDP packet every 20 ms
to the robot's tunnel address. The packet is the frame the robot's UART bridge passes on to
the ESP32 unchanged (wave_rover_pi repo, pi_uart_bridge.py):

    S|LX:0|LY:0|RX:0|RY:0|LT:0|RT:0|DPX:0|DPY:0|A:0|...|E\n

Nothing is sent while no controller is connected. The robot stops by itself when packets stop
arriving (timeout in pi_uart_bridge.py), so a lost controller, a crash here or a lost radio link
all end the same way.

Runs as controller-tx.service (INSTALL.md §3.6).
"""

import select
import socket
import struct
import time

CONTROLLER_DEV = "/dev/input/js0"   # created by the kernel's xpad driver while a controller is connected
ROBOT_ADDR = ("10.5.0.2", 5800)     # robot end of the wfb-ng tunnel (drone-wfb); port chosen by us, also in pi_uart_bridge.py

# 50 Hz. Measured 2026-12-05 (SETUP_LOG.md): while the robot sends video, ~21% of tunnel packets
# towards the robot are lost, at most 3 in a row; at 50 Hz the longest gap was 80 ms.
SEND_INTERVAL = 0.02  # s

# Linux joystick API (linux/joystick.h): 8-byte events, time (u32 ms), value (s16), type (u8), number (u8)
JS_EVENT = struct.Struct("IhBB")
JS_EVENT_BUTTON = 0x01
JS_EVENT_AXIS = 0x02
JS_EVENT_INIT = 0x80  # flag on the events that report the starting state

# Axis and button numbers under the kernel's xpad driver, Xbox 360 Wireless Receiver (045e:0719).
# Measured on the ground station 2026-12-05 (SETUP_LOG.md). Axes are -32767..32767; down and right
# are positive; triggers go from -32767 (released) to 32767 (fully pressed).
AXIS_MAP = {0: "LX", 1: "LY", 2: "LT", 3: "RX", 4: "RY", 5: "RT", 6: "DPX", 7: "DPY"}
BUTTON_MAP = {0: "A", 1: "B", 2: "X", 3: "Y", 4: "LB", 5: "RB"}

# The frame's fields, in the order the robot's bridge always sent them. BACK, START and GUIDE are
# kept so the frame is unchanged; the driver firmware does not use them, so they are not read and stay 0.
FIELDS = ["LX", "LY", "RX", "RY", "LT", "RT", "DPX", "DPY",
          "A", "B", "X", "Y", "LB", "RB", "BACK", "START", "GUIDE"]


def build_frame(state):
    return ("S|" + "|".join(f"{k}:{state[k]}" for k in FIELDS) + "|E\n").encode()


def run_controller(js, sock):
    """Read the controller and send frames until it goes away (read raises OSError)."""
    state = dict.fromkeys(FIELDS, 0)
    next_send = time.monotonic()
    last_error = ""  # differs from every real result, so the first send is printed too

    while True:
        # Read events until it is time to send. The deadline decides, not the events: while a
        # stick moves, events arrive without a pause, and waiting for one would hold back the frames.
        while True:
            timeout = next_send - time.monotonic()
            if timeout <= 0:
                break
            ready, _, _ = select.select([js], [], [], timeout)
            if ready:  # the device delivers whole 8-byte events
                _, value, etype, number = JS_EVENT.unpack(js.read(JS_EVENT.size))
                if etype & JS_EVENT_AXIS and number in AXIS_MAP:
                    state[AXIS_MAP[number]] = value
                elif etype & JS_EVENT_BUTTON and number in BUTTON_MAP:
                    state[BUTTON_MAP[number]] = value

        try:
            sock.sendto(build_frame(state), ROBOT_ADDR)
            error = None
        except OSError as e:  # e.g. the tunnel interface is not up yet
            error = str(e)
        if error != last_error:  # print changes only, not 50 times a second
            print(f"send failed: {error}" if error else "sending to the robot", flush=True)
            last_error = error

        next_send += SEND_INTERVAL
        if next_send < time.monotonic():  # fell behind (e.g. the Pi was busy): don't send a burst
            next_send = time.monotonic()


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"controller_tx: {CONTROLLER_DEV} -> {ROBOT_ADDR[0]}:{ROBOT_ADDR[1]} every {SEND_INTERVAL * 1000:.0f} ms", flush=True)

    while True:
        try:
            with open(CONTROLLER_DEV, "rb", buffering=0) as js:
                print("controller connected", flush=True)
                run_controller(js, sock)
        except FileNotFoundError:
            time.sleep(1)  # no js0: receiver unplugged, or no controller connected
        except OSError as e:
            print(f"controller gone: {e}", flush=True)
            time.sleep(1)


if __name__ == "__main__":
    main()
