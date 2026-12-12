#!/usr/bin/env python3
"""
Treasure hunt game on the ground station: the game screen and the operator's buttons.

The kids drive the robot from station to station, watching the robot's video on the
ground station's screen. When they win at a station, the operator presses "pass" and the
robot's RoArm-M3 arm draws the next digit of the padlock code in the air. After the last
station they know the whole code and can open the padlock.

Usage:   python3 game.py <code>        e.g.  python3 game.py 1538
The code is only given here, never stored, so it can change without touching the repo.
Stop play.sh first: both receive the video on UDP 5600. Esc or q on a keyboard attached to
the ground station, or Ctrl+C in the terminal, ends the game.

The screen shows the robot's video full screen (the same pipeline as play.sh, but the frames
are drawn by this script) with a line of Polish text at the top and the station in the
bottom right corner:

    moment                                   text at the top                  corner
    start, and after each digit              Znajdź stację 1!                 Stacja 1 z 4
    after pass, while the arm draws          Brawo! Patrz na robota!          Stacja 1 z 4
    after redraw, while the arm draws        Patrz jeszcze raz!               Stacja 1 z 4
    after the drawing, for WRITE_TIME        Zapisz cyfrę!                    Stacja 1 z 4
    after the last digit                     Masz cały kod! Otwórz kłódkę!    Stacja 4 z 4
    no video from the robot                  Czekam na obraz z robota…        (as above)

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
digit, or when it finished: the screen follows LOCKOUT_TIME instead. If the arm did not draw
(e.g. the radio link was down), wait out the lockout and press redraw.

Run by hand over ssh (INSTALL.md §3.6). The terminal shows the operator's details (request
numbers, ignored presses); the screen shows only what the kids need.
"""

import math
import os
import random
import select
import socket
import struct
import sys
import time

os.environ.setdefault("DISPLAY", ":0")  # the ground station's screen, as in play.sh; set before pygame starts

import gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst
import pygame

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
# The screen shows "watch the robot" for this long too.
LOCKOUT_TIME = 20.0     # s

# How long "Zapisz cyfrę!" (write down the digit) stays after the drawing. Pragmatic guess:
# enough to write one digit on a card; check at the rehearsal.
WRITE_TIME = 5.0        # s

# The driver board reads <seq> as an unsigned int and the bridge accepts up to 9 digits
SEQ_LIMIT = 10 ** 9

# Video: the same pipeline as fpv/play.sh up to the decoder, then the frames are converted to
# RGB at the size they are drawn and handed to this script. appsink keeps only the newest frame,
# so a slow moment here never builds up delay. Measured on the ground station 2026-12-12
# (screen 1024x600): 30 fps, ~3.5 ms per frame to draw, no difference in delay to play.sh by eye.
VIDEO_PIPELINE = ('udpsrc port=5600 caps="application/x-rtp,media=video,encoding-name=H264,payload=96" '
                  "! rtpjitterbuffer latency=50 ! rtph264depay ! h264parse ! avdec_h264 "
                  "! videoconvert ! videoscale ! video/x-raw,format=RGB,width={w},height={h} "
                  "! appsink name=sink max-buffers=1 drop=true sync=false")
VIDEO_ASPECT = (16, 9)      # the robot's camera sends 1280x720 (fpv/cam.sh)

# "No video" is shown after this long without a frame. Frames come every 33 ms (30 fps);
# 2 s is a pragmatic choice, so a short radio dropout keeps the last picture instead of
# flashing the message.
NO_VIDEO_TIME = 2.0         # s

# The main loop waits at most this long for a frame, so the controller is read and request
# copies go out at least this often (REPEAT_INTERVAL is 20 ms). Pragmatic.
LOOP_TIMEOUT = 0.01         # s

# Text look. Font: DejaVu Sans Bold, installed on the ground station and has all Polish letters
# (checked 2026-12-12). Sizes are fractions of the screen height (pragmatic: on the 1024x600
# screen 42 px for the main line, 25 px for the corner).
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
BIG_TEXT_HEIGHT = 1 / 14
SMALL_TEXT_HEIGHT = 1 / 24
TEXT_COLOUR = (255, 255, 255)
TEXT_BACKGROUND = (0, 0, 0, 160)    # black, ~60% opaque, so the text reads on any picture


def parse_code(args):
    """The padlock code from the command line: digits only, e.g. 1538."""
    if len(args) != 1 or not args[0].isascii() or not args[0].isdigit():
        sys.exit("usage: game.py <code>   (digits only, e.g. game.py 1538)")
    return args[0]


class Game:
    """The station counter, the request being sent, the lockout and the screen texts."""

    def __init__(self, code):
        self.code = code
        self.stations_done = 0
        # Random first <seq>: the driver board remembers the last <seq> it acted on, so after a
        # restart of this script counting from 1 again could repeat it and the press would be ignored
        self.seq = random.randrange(SEQ_LIMIT)
        self.packet = None          # request being repeated, or None
        self.repeat_until = 0.0     # time.monotonic() when its repeating ends
        self.next_send = 0.0        # time.monotonic() when the next copy is due
        self.locked_until = 0.0     # time.monotonic() until which presses are ignored (the arm draws)
        self.last_action = None     # "pass" or "redraw": what the screen says while the arm draws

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
        self.last_action = action
        print(f"{action}: station {self.stations_done} of {len(self.code)}, drawing {digit} (request {self.seq})", flush=True)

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

    def texts(self, now):
        """
        The screen's two texts for this moment: (line at the top, corner).

        Walkthrough with the code 1873, pass pressed at t = 100 s:
            t <  100        "Znajdź stację 1!"           corner "Stacja 1 z 4"
            100 .. 120      "Brawo! Patrz na robota!"    corner "Stacja 1 z 4"   (LOCKOUT_TIME)
            120 .. 125      "Zapisz cyfrę!"              corner "Stacja 1 z 4"   (WRITE_TIME)
            t >= 125        "Znajdź stację 2!"           corner "Stacja 2 z 4"
        After the 4th digit the last line is "Masz cały kod! Otwórz kłódkę!" instead.
        """
        total = len(self.code)
        if now < self.locked_until:
            big = "Brawo! Patrz na robota!" if self.last_action == "pass" else "Patrz jeszcze raz!"
            return big, f"Stacja {self.stations_done} z {total}"
        if now < self.locked_until + WRITE_TIME:
            return "Zapisz cyfrę!", f"Stacja {self.stations_done} z {total}"
        if self.stations_done == total:
            return "Masz cały kod! Otwórz kłódkę!", f"Stacja {total} z {total}"
        return f"Znajdź stację {self.stations_done + 1}!", f"Stacja {self.stations_done + 1} z {total}"


class Controller:
    """
    Reads the Xbox controller without waiting, so the video keeps running:
      1. While js0 is missing, try to open it once a second.
      2. Read every button event that is waiting, keep track of whether BACK is held.
      3. START or GUIDE pressed while BACK is held -> pass or redraw.
    Starting-state events (JS_EVENT_INIT) only update BACK, so a button already held when the
    controller connects does not count as a press.
    """

    def __init__(self):
        self.fd = None
        self.next_open = 0.0
        self.is_back_held = False
        self.is_waiting_printed = False

    def poll(self, game):
        if self.fd is None:
            if time.monotonic() < self.next_open:
                return
            self.next_open = time.monotonic() + 1.0
            try:
                self.fd = os.open(CONTROLLER_DEV, os.O_RDONLY | os.O_NONBLOCK)
            except FileNotFoundError:  # no js0: receiver unplugged, or no controller connected
                if not self.is_waiting_printed:
                    print("waiting for the controller", flush=True)
                    self.is_waiting_printed = True
                return
            except OSError as e:
                print(f"controller not opened: {e}", flush=True)
                return
            print("controller connected", flush=True)
            self.is_waiting_printed = False
            self.is_back_held = False

        try:
            while select.select([self.fd], [], [], 0)[0]:
                data = os.read(self.fd, JS_EVENT.size)  # the device delivers whole 8-byte events
                if len(data) != JS_EVENT.size:
                    raise OSError(f"short read ({len(data)} bytes)")
                _, value, etype, number = JS_EVENT.unpack(data)
                if not etype & JS_EVENT_BUTTON:
                    continue
                if number == BUTTON_BACK:
                    self.is_back_held = value == 1
                elif value == 1 and self.is_back_held and not etype & JS_EVENT_INIT:
                    if number == BUTTON_START: game.press("pass")
                    elif number == BUTTON_GUIDE: game.press("redraw")
        except OSError as e:  # controller switched off or receiver unplugged
            print(f"controller gone: {e}", flush=True)
            os.close(self.fd)
            self.fd = None


class Screen:
    """The full-screen window: the video picture with the two texts on top."""

    def __init__(self):
        pygame.init()
        self.surface = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        pygame.mouse.set_visible(False)
        self.width, self.height = self.surface.get_size()

        # Fit the video into the screen keeping its shape, at an even size (the scaler's
        # output). E.g. 1024x600 screen: 1024x576, with a 12 px black bar above and below.
        aw, ah = VIDEO_ASPECT
        if self.width * ah // aw <= self.height:
            vw, vh = self.width, self.width * ah // aw
        else:
            vw, vh = self.height * aw // ah, self.height
        self.video_size = (vw // 2 * 2, vh // 2 * 2)
        self.video_pos = ((self.width - self.video_size[0]) // 2, (self.height - self.video_size[1]) // 2)

        self.big_font = pygame.font.Font(FONT_PATH, int(self.height * BIG_TEXT_HEIGHT))
        self.small_font = pygame.font.Font(FONT_PATH, int(self.height * SMALL_TEXT_HEIGHT))
        self.cache = {}  # text -> rendered box, so each text is rendered once
        print(f"screen {self.width}x{self.height}, video drawn at {self.video_size[0]}x{self.video_size[1]}", flush=True)

    def text_box(self, font, text):
        """The text in white on a see-through black box, rendered once and then reused."""
        key = (id(font), text)
        if key not in self.cache:
            rendered = font.render(text, True, TEXT_COLOUR)
            pad_x, pad_y = rendered.get_height() // 2, rendered.get_height() // 5
            box = pygame.Surface((rendered.get_width() + 2 * pad_x, rendered.get_height() + 2 * pad_y), pygame.SRCALPHA)
            box.fill(TEXT_BACKGROUND)
            box.blit(rendered, (pad_x, pad_y))
            self.cache[key] = box
        return self.cache[key]

    def draw_frame(self, sample):
        """Draw one video frame from GStreamer."""
        buf = sample.get_buffer()
        ok, info = buf.map(Gst.MapFlags.READ)
        if not ok:
            return
        try:
            self.surface.blit(pygame.image.frombuffer(info.data, self.video_size, "RGB"), self.video_pos)
        finally:
            buf.unmap(info)

    def draw_no_video(self):
        self.surface.fill((0, 0, 0))

    def show(self, big, small):
        """Put the texts on top of what is drawn and show it."""
        margin = self.height // 30
        box = self.text_box(self.big_font, big)
        self.surface.blit(box, ((self.width - box.get_width()) // 2, margin))
        box = self.text_box(self.small_font, small)
        self.surface.blit(box, (self.width - box.get_width() - margin, self.height - box.get_height() - margin))
        pygame.display.flip()


def main():
    """
    1. Check the code, open the window and start the video pipeline.
    2. Loop: wait up to LOOP_TIMEOUT for a frame; read the controller; send a request copy
       when due; draw the frame (or a black screen after NO_VIDEO_TIME without one) with the
       texts for this moment.
    """
    game = Game(parse_code(sys.argv[1:]))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"game: code {game.code} ({len(game.code)} stations), requests to {ROBOT_ADDR[0]}:{ROBOT_ADDR[1]}", flush=True)
    print("hold BACK + press START = pass, hold BACK + press GUIDE = redraw", flush=True)

    Gst.init(None)
    screen = Screen()
    pipeline = Gst.parse_launch(VIDEO_PIPELINE.format(w=screen.video_size[0], h=screen.video_size[1]))
    sink = pipeline.get_by_name("sink")
    if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        sys.exit("video pipeline did not start")

    controller = Controller()
    last_frame = -NO_VIDEO_TIME     # time.monotonic() of the last frame; starts as "no video"
    last_no_video_draw = 0.0
    is_video = None                 # for printing changes only
    try:
        while True:
            for event in pygame.event.get():
                if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_q)):
                    return

            sample = sink.emit("try-pull-sample", int(LOOP_TIMEOUT * Gst.SECOND))
            controller.poll(game)
            game.send_due(sock)

            now = time.monotonic()
            if sample is not None:
                last_frame = now
                screen.draw_frame(sample)
                big, small = game.texts(now)
            elif now - last_frame >= NO_VIDEO_TIME:
                if now - last_no_video_draw < 0.1:  # no frames to pace the loop: redraw 10 times a second
                    continue
                last_no_video_draw = now
                screen.draw_no_video()
                big, small = "Czekam na obraz z robota…", game.texts(now)[1]
            else:
                continue  # between frames: keep the last picture
            screen.show(big, small)

            if is_video != (sample is not None):
                is_video = sample is not None
                print("video arriving" if is_video else "no video from the robot (robot booted? play.sh stopped?)", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        pipeline.set_state(Gst.State.NULL)
        pygame.quit()


if __name__ == "__main__":
    main()
