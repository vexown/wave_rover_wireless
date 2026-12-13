#!/usr/bin/env python3
"""
Treasure hunt game on the ground station: the game screen, the stations' markers, the kids'
signs (hand signs, poses, faces) and the operator's buttons.

The kids drive the robot to 4 stations, in any order, watching the robot's video on the
ground station's screen (or carry a station to the robot). Each station carries an ArUco
marker; when the camera sees it, the screen shows that station's challenge. When the kids
win it (the script sees the station's sign, or the operator presses "pass"), the
robot's RoArm-M3 arm draws that station's digit of the padlock code in the air. The kids write it into box number N on their card (station N
= box N = the code's N-th digit). After all 4 they know the whole code and can open the padlock.

Usage:   ~/game-venv/bin/python3 game.py [code]        e.g.  ... game.py 1538
(the venv with MediaPipe, INSTALL.md §3.6). Without a code on the command line it is read from
CODE_FILE on the ground station (one line, e.g. 1538), which the desktop icon relies on
(game-start.sh). Either way the code is never in the repo, so it can change without touching it.
Stop play.sh first: both receive the video on UDP 5600. A finger held on the screen's top left
corner for QUIT_HOLD_TIME, Esc or q on a keyboard attached to the ground station, or Ctrl+C in
the terminal ends the game.

Markers: ArUco dictionary DICT_4X4_50, marker ID N on station N (IDs 1-4), black square 5 cm
wide with a white margin around it, printed on matte paper. Tested 2026-12-13 with the robot's
camera: a 5 cm marker is read from right in front of the lens to ~2 m, also tilted.

The screen shows the robot's video full screen (the same pipeline as play.sh, but the frames
are drawn by this script) with Polish text at the top and the score in the bottom right corner:

    moment                                    text at the top                    corner
    no station on screen                      Znajdź stację!                     Zaliczone: 0 z 4
    station N's marker seen                   station N's challenge (CHALLENGES) Zaliczone: 0 z 4
    a station already done is seen            Ta stacja jest już zaliczona!      Zaliczone: 1 z 4
    after pass, while the arm draws           Brawo! Patrz na robota!            Zaliczone: 1 z 4
    after redraw, while the arm draws         Patrz jeszcze raz!                 Zaliczone: 1 z 4
    after the drawing, for WRITE_TIME         Wpisz cyfrę w kratkę nr N!         Zaliczone: 1 z 4
    all stations done                         Masz cały kod! Otwórz kłódkę!      Zaliczone: 4 z 4
    no video from the robot                   Czekam na obraz z robota…          (as above)

A station's challenge stays on the screen when its marker leaves the picture (the kids look
at the robot, not at the station, while they do it), until it is won or another station is seen.

Signs: each station's challenge is won by itself when a kid shows the station's "sign" to the
camera and holds it for about a second (SignReader, rules at SIGN_HOLD_TIME). A sign is what
the challenge asks for: a hand sign (thumbs up, V), a body pose (reindeer antlers) or a face
(mouth wide open). MediaPipe reads them, with one model for each kind (SIGN_KIND). Signs are
only read while a challenge is on the screen, and only with the model it needs: reading costs
processor time, and without it the video keeps a higher frame rate while the kids drive. When
a sign is not read, the operator wins the challenge with the pass button.

Buttons on the Xbox controller (the same one the kids drive with; it can be read by
controller_tx.py and by this script at the same time):

    hold BACK + press START   pass:   the challenge on the screen is won, draw its digit.
                                      With no challenge on the screen: draw the lowest
                                      station not done yet (the game stays playable when a
                                      marker is not read).
    hold BACK + press GUIDE   redraw: draw the last digit again (e.g. the kids missed it)

What happens on a press, step by step:
  1. Pass takes the digit of the station on the screen and marks the station done; redraw
     takes the digit drawn last. Either one gets a new request number <seq>.
  2. The request D|<seq>|<digit>|E\n is sent to the robot as a UDP packet every 20 ms for 1 s.
     About 1 packet in 5 towards the robot is lost, so it is sent many times.
  3. The robot's UART bridge passes every copy on to the driver board (wave_rover_pi repo,
     pi_uart_bridge.py). The driver board acts on each <seq> once and asks the arm to draw the
     digit (wave_rover_driver repo); how the arm draws it is in the wave_rover_RoArmM3 repo.

Example with the code 1538 (station 1 -> 1, station 2 -> 5, station 3 -> 3, station 4 -> 8):
    marker 3 seen  -> station 3's challenge on the screen
    pass           -> the arm draws 3, then "Wpisz cyfrę w kratkę nr 3!", "Zaliczone: 1 z 4"
    redraw         -> the arm draws 3 again
    marker 3 seen  -> "Ta stacja jest już zaliczona!"
    marker 1 seen  -> station 1's challenge; pass -> the arm draws 1, "Zaliczone: 2 z 4"
    ...
    pass after the 4th station -> nothing sent: all 4 digits are drawn

Nothing goes back from the robot, so this script does not know whether the arm drew the
digit, or when it finished: the screen follows LOCKOUT_TIME instead. If the arm did not draw
(e.g. the radio link was down), wait out the lockout and press redraw.

Run by hand over ssh (INSTALL.md §3.6). The terminal shows the operator's details (request
numbers, stations seen, signs held, ignored presses, and every STATS_INTERVAL the video and
sign reading rates); the screen shows only what the kids need.
"""

import collections
import math
import os
import random
import select
import socket
import struct
import sys
import threading
import time

os.environ.setdefault("DISPLAY", ":0")  # the ground station's screen, as in play.sh; set before pygame starts

import cv2
import gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision as mp_vision
import numpy as np
import pygame

# Each station's challenge: the text shown while its marker is (or was last) in the picture.
# Station N = marker ID N = box N on the kids' card = the code's N-th digit.
# Each text fits one line on the 1024x600 screen (widest ~810 of 1024 px, measured
# with the font at BIG_TEXT_HEIGHT 2026-12-13).
CHALLENGES = {
    1: "Pokaż robotowi kciuk w górę!",
    2: "Zrób rogi renifera!",
    3: "Pokaż robotowi znak V!",
    4: "Otwórz szeroko buzię: ho ho ho!",
}

# Markers: OpenCV's predefined ArUco dictionary with 50 markers of 4x4 cells (OpenCV 4.6 API,
# the version Pi OS bookworm installs). A small dictionary has markers that differ more from
# each other, so fewer misreads.
MARKER_DICTIONARY = cv2.aruco.DICT_4X4_50

# A marker counts as seen when it is in at least CONFIRM_HITS of the last CONFIRM_FRAMES frames.
# Measured 2026-12-13 (robot camera, 5 cm marker): the real marker was found in 86-97% of the
# frames held still at ~2 m and 38-71% while moved and twisted; things in the room were read
# as markers that are not ours (IDs 37, 45) in single frames, 5 times in ~100 s. 5 of 10
# frames (~0.33 s at 30 fps) is a pragmatic choice between the two: a real marker counts
# within a fraction of a second even when it is found in only every other frame, a
# single-frame misread never does.
CONFIRM_FRAMES = 10
CONFIRM_HITS = 5

# How long "Ta stacja jest już zaliczona!" stays after the done station's marker was last seen.
# Pragmatic guess: long enough to read it; check at the rehearsal.
DONE_TEXT_TIME = 3.0        # s

# Signs: the sign that wins each station, and which kind of reading finds it (SignReader):
#   hand: the sign's name as MediaPipe's Gesture Recognizer gives it (its built-in signs:
#         Thumb_Up, Thumb_Down, Open_Palm, Closed_Fist, Victory, Pointing_Up, ILoveYou, and
#         None for a hand showing none of them). Chosen by a test with the robot's camera
#         2026-12-13: Thumb_Up and Victory were read well; Open_Palm only with the hand far
#         from the lens, Closed_Fist mostly read as None or Thumb_Down.
#   pose: "Antlers", from the Pose Landmarker's body points (is_antlers)
#   face: "MouthOpen", from the Face Landmarker's jawOpen score (is_mouth_open)
SIGN_FOR_STATION = {
    1: "Thumb_Up",
    2: "Antlers",
    3: "Victory",
    4: "MouthOpen",
}
SIGN_KIND = {"Thumb_Up": "hand", "Victory": "hand", "Antlers": "pose", "MouthOpen": "face"}

# Model files (INSTALL.md §3.6). Pose: "full", the middle of Google's three sizes; ~75 ms per
# reading in the test (2026-12-13), "heavy" would be slower still.
MODELS = {
    "hand": os.path.expanduser("~/models/gesture_recognizer.task"),
    "pose": os.path.expanduser("~/models/pose_landmarker_full.task"),
    "face": os.path.expanduser("~/models/face_landmarker.task"),
}

# Antlers: both hands on top of the head. Measured in shoulder widths (sw, the distance between
# the shoulder points), so the rule fits kids and adults alike; y grows downwards in the picture:
#     up   = (nose.y - wrist.y) / sw    both wrists: ANTLERS_UP_MIN <= up <= ANTLERS_UP_MAX
#     side = |wrist.x - nose.x| / sw    both wrists: side <= ANTLERS_SIDE_MAX
# and the nose, shoulders and wrists all visible (MediaPipe's visibility >= POSE_VISIBILITY_MIN).
# Measured 2026-12-13, adult kneeling ~1 m from the robot, hands on the head with the fingers
# spread: up +0.2..+0.8, side 0.4..0.6, visibility 0.93-1.00; hands down: up -1.9..-3.0.
# The limits are pragmatic margins around that: up >= 0.1 keeps hands at the cheeks or chin out,
# up <= 1.2 arms stretched straight up, side <= 1.2 arms spread wide (those three not yet
# measured; check at the rehearsal).
ANTLERS_UP_MIN = 0.1
ANTLERS_UP_MAX = 1.2
ANTLERS_SIDE_MAX = 1.2
POSE_VISIBILITY_MIN = 0.5
# MediaPipe's pose point numbers (its 33-point body model)
NOSE, LEFT_SHOULDER, RIGHT_SHOULDER, LEFT_WRIST, RIGHT_WRIST = 0, 11, 12, 15, 16

# Mouth open: MediaPipe's jawOpen score (0 closed .. 1 wide open). Measured 2026-12-13, adult
# kneeling, three distances up to ~1 m: open 0.62-0.93, closed 0.00-0.17, a big smile 0.00-0.05.
# 0.5 is a pragmatic line between the two.
JAW_OPEN_MIN = 0.5

# A sign counts as held when, over the last SIGN_HOLD_TIME:
#   - the reader has been watching for at least SIGN_WATCH_TIME (its oldest reading in that
#     time is at least that old), so a sign has to be held about a second however fast or slow
#     the model is, and
#   - the sign is in at least SIGN_HOLD_SHARE of the readings, and there are at least
#     SIGN_MIN_READINGS of them.
# Measured 2026-12-13: in the tests alone the readers managed 12-20 readings a second (hand),
# ~12 (pose), ~28 (face); in the game, beside the video and the markers, the pose reader managed
# only ~8 (120 ms each). The hand sign and the antlers flickered between yes and no while held.
# 1 s is the hold agreed for the game. Readings older than 1 s are dropped, so the oldest one
# left is up to one reading's time younger than 1 s: 0.8 s still counts readings of up to
# ~200 ms. 60% is a pragmatic guess against the flicker. 3 readings: below that a share means
# nothing (1 of 1 is 100%); a safety net for a very slow model. Check at the rehearsal.
SIGN_HOLD_TIME = 1.0        # s
SIGN_WATCH_TIME = 0.8       # s
SIGN_HOLD_SHARE = 0.6
SIGN_MIN_READINGS = 3

# How often the terminal shows the video and sign reading rates. Pragmatic.
STATS_INTERVAL = 30.0       # s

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

# How long "Wpisz cyfrę w kratkę nr N!" (write the digit in box N) stays after the drawing.
# Pragmatic: 5 s was too short to be sure the kids read it (robot test 2026-12-13); 15 s,
# check at the rehearsal. Markers are not acted on during this time either.
WRITE_TIME = 15.0       # s

# Where the padlock code is read from when none is given on the command line (parse_code). Outside
# the repo, so the code is never committed; the desktop icon starts the game this way.
CODE_FILE = os.path.expanduser("~/.config/treasure-hunt/code")

# The driver board reads <seq> as an unsigned int and the bridge accepts up to 9 digits
SEQ_LIMIT = 10 ** 9

# Video: the same pipeline as fpv/play.sh up to the decoder, then split in three (tee):
#   show   -> RGB at the size it is drawn            -> appsink "show"   (drawn with pygame)
#   detect -> grey at the camera's full 1280x720     -> appsink "detect" (ArUco markers)
#   signs  -> RGB at SIGN_FRAME_SIZE                 -> appsink "signs"  (signs, SignReader)
# Each appsink, and the queue in front of it, keeps only the newest frame, so a slow moment
# here never builds up delay and one branch never holds up the other.
# Measured on the ground station (screen 1024x600): showing alone 30 fps, ~3.5 ms per frame to
# draw, no difference in delay to play.sh by eye (2026-12-12); with marker detection on the
# full frame ~29 fps, detection ~12 ms per frame on average, at most ~44 ms (2026-12-13, the
# same pipeline in a test script).
VIDEO_PIPELINE = ('udpsrc port=5600 caps="application/x-rtp,media=video,encoding-name=H264,payload=96" '
                  "! rtpjitterbuffer latency=50 ! rtph264depay ! h264parse ! avdec_h264 ! tee name=t "
                  "t. ! queue leaky=downstream max-size-buffers=1 ! videoconvert ! videoscale "
                  "! video/x-raw,format=RGB,width={w},height={h} ! appsink name=show max-buffers=1 drop=true sync=false "
                  "t. ! queue leaky=downstream max-size-buffers=1 ! videoconvert "
                  "! video/x-raw,format=GRAY8 ! appsink name=detect max-buffers=1 drop=true sync=false "
                  "t. ! queue leaky=downstream max-size-buffers=1 ! videoconvert ! videoscale "
                  "! video/x-raw,format=RGB,width={sw},height={sh} ! appsink name=signs max-buffers=1 drop=true sync=false")
# Frame size for the signs: the size of the 2026-12-13 tests (half the camera's width and
# height), where a reading took on average 42-74 ms (hand, at most ~100 ms), ~75 ms (pose,
# at most ~130 ms), ~26 ms (face).
SIGN_FRAME_SIZE = (640, 360)
VIDEO_ASPECT = (16, 9)      # the robot's camera sends 1280x720 (fpv/cam.sh)

# "No video" is shown after this long without a frame. Frames come every 33 ms (30 fps);
# 2 s is a pragmatic choice, so a short radio dropout keeps the last picture instead of
# flashing the message.
NO_VIDEO_TIME = 2.0         # s

# The main loop waits at most this long for a frame, so the controller is read and request
# copies go out at least this often (REPEAT_INTERVAL is 20 ms). Pragmatic.
LOOP_TIMEOUT = 0.01         # s

# Quitting by touch: a finger held in the top left corner (QUIT_CORNER of the screen's width and
# height) for QUIT_HOLD_TIME. Started from the desktop icon there is no terminal and maybe no
# keyboard. Pragmatic: a corner a kid has no reason to touch, and long enough not to happen by
# accident.
QUIT_CORNER = 0.15
QUIT_HOLD_TIME = 3.0        # s

# Text look. Font: DejaVu Sans Bold, installed on the ground station and has all Polish letters
# (checked 2026-12-12). Sizes are fractions of the screen height (pragmatic: on the 1024x600
# screen 42 px for the main line, 25 px for the corner).
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
BIG_TEXT_HEIGHT = 1 / 14
SMALL_TEXT_HEIGHT = 1 / 24
TEXT_COLOUR = (255, 255, 255)
TEXT_BACKGROUND = (0, 0, 0, 160)    # black, ~60% opaque, so the text reads on any picture


def parse_code(args):
    """
    The padlock code, one digit per station, e.g. 1538: from the command line, or with nothing
    there from CODE_FILE.
    """
    if len(args) > 1:
        sys.exit(f"usage: game.py [code]   ({len(CHALLENGES)} digits, one per station, e.g. game.py 1538)")
    if args:
        code, source = args[0], "the command line"
    else:
        try:
            with open(CODE_FILE, encoding="ascii") as f:
                code, source = f.read().strip(), CODE_FILE
        except (OSError, UnicodeDecodeError) as e:
            sys.exit(f"no code given and {CODE_FILE} not read ({e}); INSTALL.md §3.6")
    if not code.isascii() or not code.isdigit() or len(code) != len(CHALLENGES):
        sys.exit(f"code from {source} must be {len(CHALLENGES)} digits, one per station, e.g. 1538")
    return code


class Game:
    """The stations done, the challenge on the screen, the request being sent, the lockout and the texts."""

    def __init__(self, code):
        self.code = code
        self.done = set()           # stations whose digit has been drawn
        self.on_screen = None       # station whose challenge is shown, or None
        self.drawn = None           # station whose digit was drawn last (for redraw and "box N")
        self.done_text_until = 0.0  # time.monotonic() until which "already done" is shown
        # Random first <seq>: the driver board remembers the last <seq> it acted on, so after a
        # restart of this script counting from 1 again could repeat it and the press would be ignored
        self.seq = random.randrange(SEQ_LIMIT)
        self.packet = None          # request being repeated, or None
        self.repeat_until = 0.0     # time.monotonic() when its repeating ends
        self.next_send = 0.0        # time.monotonic() when the next copy is due
        self.locked_until = 0.0     # time.monotonic() until which presses are ignored (the arm draws)
        self.last_action = None     # "pass" or "redraw": what the screen says while the arm draws

    def is_busy(self, now):
        """True while the arm draws and the kids write the digit down: markers are not acted on."""
        return now < self.locked_until + WRITE_TIME

    def markers_seen(self, stations, now):
        """
        React to the stations whose markers count as seen in this frame (MarkerFilter).
          - nothing while the arm draws, the kids write, or all stations are done
          - a station already done: "Ta stacja jest już zaliczona!" for DONE_TEXT_TIME
          - a station not done: its challenge goes on the screen (it stays there until pass or
            another station is seen); with two in the picture the lower number wins
        """
        if self.is_busy(now) or len(self.done) == len(self.code):
            return
        for station in sorted(stations):
            if station in self.done:
                if now >= self.done_text_until: print(f"station {station} seen: already done", flush=True)
                self.done_text_until = now + DONE_TEXT_TIME
        new = sorted(stations - self.done)
        if new and self.on_screen not in new:
            self.on_screen = new[0]
            print(f"station {self.on_screen} seen: its challenge is on the screen", flush=True)

    def sign_kind(self, now):
        """The kind of reading the challenge on the screen needs ("hand", "pose", "face"), or
        None when there is nothing to read: SignReader reads only then, and only that kind."""
        if self.is_busy(now) or self.on_screen not in SIGN_FOR_STATION:
            return None
        return SIGN_KIND[SIGN_FOR_STATION[self.on_screen]]

    def signs_held(self, signs, now):
        """
        React to the signs held right now (SignReader.held): when the challenge on the
        screen is won by a sign (SIGN_FOR_STATION) and that sign is held, the challenge is won
        as if the operator pressed pass. Another station's sign does not count.
        """
        if self.is_busy(now) or self.on_screen not in SIGN_FOR_STATION:
            return
        sign = SIGN_FOR_STATION[self.on_screen]
        if sign in signs:
            print(f"station {self.on_screen}: {sign} held", flush=True)
            self.press("pass")

    def press(self, action):
        """Handle a pass or redraw press (or a held sign, as pass): pick the digit and start sending it."""
        now = time.monotonic()
        if now < self.locked_until:
            print(f"{action} ignored: the arm may still be drawing ({math.ceil(self.locked_until - now)} s left)", flush=True)
            return

        if action == "pass":
            if len(self.done) == len(self.code):
                print(f"pass ignored: all {len(self.code)} digits are drawn", flush=True)
                return
            if self.on_screen is None:  # no marker read: the lowest station not done yet
                self.on_screen = min(set(range(1, len(self.code) + 1)) - self.done)
                print(f"pass with no station on the screen: taking station {self.on_screen}", flush=True)
            self.drawn = self.on_screen
            self.done.add(self.drawn)
            self.on_screen = None
        elif self.drawn is None:
            print("redraw ignored: no digit drawn yet", flush=True)
            return

        digit = self.code[self.drawn - 1]
        self.seq = (self.seq + 1) % SEQ_LIMIT
        self.packet = f"D|{self.seq}|{digit}|E\n".encode()
        self.repeat_until = now + REPEAT_TIME
        self.next_send = now
        self.locked_until = now + LOCKOUT_TIME
        self.done_text_until = 0.0
        self.last_action = action
        print(f"{action}: station {self.drawn} ({len(self.done)} of {len(self.code)} done), drawing {digit} (request {self.seq})", flush=True)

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
        The screen's two texts for this moment: (text at the top, corner). The first rule that
        fits wins:
            the arm draws (LOCKOUT_TIME)         "Brawo! Patrz na robota!" / "Patrz jeszcze raz!"
            then for WRITE_TIME                  "Wpisz cyfrę w kratkę nr N!"
            all stations done                    "Masz cały kod! Otwórz kłódkę!"
            a done station was just seen         "Ta stacja jest już zaliczona!"
            a challenge is on the screen         its text from CHALLENGES
            otherwise                            "Znajdź stację!"
        The corner always shows the score, e.g. "Zaliczone: 1 z 4".

        Walkthrough with the code 1873: marker 2 seen at t = 90 s, pass at t = 100 s:
            t <  90         "Znajdź stację!"                 "Zaliczone: 0 z 4"
            90 .. 100       "Zrób rogi renifera!"            "Zaliczone: 0 z 4"
            100 .. 120      "Brawo! Patrz na robota!"        "Zaliczone: 1 z 4"   (the arm draws 8)
            120 .. 135      "Wpisz cyfrę w kratkę nr 2!"     "Zaliczone: 1 z 4"
            t >= 135        "Znajdź stację!"                 "Zaliczone: 1 z 4"
        """
        corner = f"Zaliczone: {len(self.done)} z {len(self.code)}"
        if now < self.locked_until:
            return ("Brawo! Patrz na robota!" if self.last_action == "pass" else "Patrz jeszcze raz!"), corner
        if now < self.locked_until + WRITE_TIME:
            return f"Wpisz cyfrę w kratkę nr {self.drawn}!", corner
        if len(self.done) == len(self.code):
            return "Masz cały kod! Otwórz kłódkę!", corner
        if now < self.done_text_until:
            return "Ta stacja jest już zaliczona!", corner
        if self.on_screen is not None:
            return CHALLENGES[self.on_screen], corner
        return "Znajdź stację!", corner


class MarkerFilter:
    """
    Finds the ArUco markers in a grey frame and says which stations count as seen.

    Step by step, for each frame:
      1. cv2.aruco.detectMarkers lists the IDs of the markers in the frame.
      2. IDs that are not a station (not in CHALLENGES) are dropped; each such ID is printed
         once, so the operator sees what the room produces.
      3. The frame's stations go into a window of the last CONFIRM_FRAMES frames.
      4. A station counts as seen when it is in at least CONFIRM_HITS frames of the window.

    Example with CONFIRM_FRAMES 10 and CONFIRM_HITS 5, marker 2 found in every other frame:
        frame     1  2  3  4  5  6  7  8  9
        found     2  -  2  -  2  -  2  -  2
        hits      1  1  2  2  3  3  4  4  5   -> station 2 counts as seen from frame 9 (~0.3 s)
    A misread ID 3 in a single frame only ever reaches 1 hit.
    """

    def __init__(self):
        self.dictionary = cv2.aruco.getPredefinedDictionary(MARKER_DICTIONARY)
        self.params = cv2.aruco.DetectorParameters_create()     # OpenCV 4.6 API
        self.window = collections.deque(maxlen=CONFIRM_FRAMES)  # one set of stations per frame
        self.unknown_printed = set()

    def update(self, gray):
        """gray: the frame as a 2-D uint8 array. Returns the set of stations counting as seen."""
        _, ids, _ = cv2.aruco.detectMarkers(gray, self.dictionary, parameters=self.params)
        found = set() if ids is None else {int(i) for i in ids.ravel()}
        for marker_id in found - CHALLENGES.keys() - self.unknown_printed:
            print(f"marker ID {marker_id} ignored: not a station", flush=True)
            self.unknown_printed.add(marker_id)
        self.window.append(found & CHALLENGES.keys())
        return {s for s in CHALLENGES if sum(s in frame for frame in self.window) >= CONFIRM_HITS}


def frame_array(sample, channels):
    """
    The frame in a GStreamer sample as a numpy array: h x w for grey (channels 1), h x w x 3
    for RGB (channels 3). A copy, so the buffer can be released at once. None when the buffer
    cannot be read.
    """
    caps = sample.get_caps().get_structure(0)
    w, h = caps.get_value("width"), caps.get_value("height")
    buf = sample.get_buffer()
    ok, info = buf.map(Gst.MapFlags.READ)
    if not ok:
        return None
    try:
        # A row in the buffer may be longer than w pixels (padding at its end), so the row
        # length comes from the buffer's size and the padding is cut off
        stride = len(info.data) // h
        rows = np.frombuffer(info.data, dtype=np.uint8, count=stride * h).reshape(h, stride)
        frame = rows[:, :w * channels].copy()
    finally:
        buf.unmap(info)
    return frame if channels == 1 else frame.reshape(h, w, channels)


def is_antlers(points):
    """
    True when one person's pose points (MediaPipe's 33) show both hands on top of the head.
    The rule and its numbers are at ANTLERS_UP_MIN. Example, shoulders 0.22 apart in the picture
    (sw), nose at y 0.40, wrists at y 0.30 and 0.31, both 0.11 to the side of the nose:
        up   = (0.40 - 0.30) / 0.22 = 0.45 and 0.41     (between 0.1 and 1.2)
        side = 0.11 / 0.22 = 0.5                        (at most 1.2)       -> antlers
    """
    nose, wrists = points[NOSE], (points[LEFT_WRIST], points[RIGHT_WRIST])
    shoulders = (points[LEFT_SHOULDER], points[RIGHT_SHOULDER])
    if min(p.visibility for p in (nose, *shoulders, *wrists)) < POSE_VISIBILITY_MIN:
        return False
    sw = math.dist((shoulders[0].x, shoulders[0].y), (shoulders[1].x, shoulders[1].y))
    if sw == 0.0:
        return False
    return all(ANTLERS_UP_MIN <= (nose.y - w.y) / sw <= ANTLERS_UP_MAX and abs(w.x - nose.x) / sw <= ANTLERS_SIDE_MAX
               for w in wrists)


def is_mouth_open(blendshapes):
    """True when one face's blendshape scores (MediaPipe) show the mouth wide open (JAW_OPEN_MIN)."""
    return any(c.category_name == "jawOpen" and c.score >= JAW_OPEN_MIN for c in blendshapes)


class SignReader:
    """
    Reads the kids' signs in its own thread, beside the main loop, so the video keeps its
    frame rate: one reading takes up to ~75 ms (tests 2026-12-13), longer than a frame (33 ms).

    In the thread, over and over, while reading is switched on (set_kind):
      1. Take the newest frame of the "signs" branch (waits up to 0.1 s for one).
      2. Read it with the model of the kind switched on, for up to 2 people:
           hand: the Gesture Recognizer names each hand's sign       -> e.g. {"Victory"}
           pose: the Pose Landmarker's body points, is_antlers       -> {"Antlers"} or {}
           face: the Face Landmarker's scores, is_mouth_open         -> {"MouthOpen"} or {}
      3. The reading (its time and the set of sign names) is kept for SIGN_HOLD_TIME.
    Switched off, the thread only waits. Measured 2026-12-13 on the ground station: video at
    25.5-27.2 fps while reading hand signs (10-16 readings a second), against ~29 fps without.
    The thread spends its time in calls into MediaPipe's C library through ctypes.CDLL, and
    Python releases its interpreter lock during such calls (Python docs, ctypes, "Loading
    shared libraries"), so the main loop runs meanwhile.

    held() tells the main loop which signs count as held. Example with SIGN_HOLD_TIME 1 s,
    SIGN_WATCH_TIME 0.8 s, SIGN_HOLD_SHARE 0.6, and 15 readings in the last second, the oldest
    0.95 s old:
        Victory in 11 of them, None in 4    -> 11 >= 0.6 * 15 = 9: Victory is held
        Victory in 7 of them                -> 7 < 9: not held (yet)
    and just after the challenge appeared, 5 readings, all Victory, the oldest 0.4 s old:
                                            -> watched less than 0.8 s: nothing is held yet
    """

    def __init__(self, sink):
        # All three models are loaded once here (a few seconds at start); VIDEO mode follows a
        # hand, body or face from frame to frame; up to 2 of each: 2-3 kids may show it at once
        video = mp_vision.RunningMode.VIDEO
        base = lambda kind: mp_tasks.BaseOptions(model_asset_path=MODELS[kind])
        self.models = {
            "hand": mp_vision.GestureRecognizer.create_from_options(
                mp_vision.GestureRecognizerOptions(base_options=base("hand"), running_mode=video, num_hands=2)),
            "pose": mp_vision.PoseLandmarker.create_from_options(
                mp_vision.PoseLandmarkerOptions(base_options=base("pose"), running_mode=video, num_poses=2)),
            "face": mp_vision.FaceLandmarker.create_from_options(
                mp_vision.FaceLandmarkerOptions(base_options=base("face"), running_mode=video, num_faces=2,
                                                output_face_blendshapes=True)),
        }
        self.sink = sink
        self.lock = threading.Lock()        # guards kind, readings, n_readings, busy_time
        self.kind = None                    # "hand", "pose", "face" or None
        self.readings = collections.deque() # (time.monotonic() of the frame, frozenset of sign names), oldest first
        self.n_readings = 0                 # since the last stats()
        self.busy_time = 0.0                # s spent recognising since the last stats()
        self.active = threading.Event()     # set: read signs; clear: only wait
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="signs", daemon=True)
        self.thread.start()

    def run(self):
        last_ms = -1
        while not self.stop.is_set():
            if not self.active.wait(0.1):   # checks stop at least every 0.1 s
                continue
            sample = self.sink.emit("try-pull-sample", int(0.1 * Gst.SECOND))
            if sample is None:
                continue
            rgb = frame_array(sample, 3)
            if rgb is None:
                continue
            with self.lock:
                kind = self.kind
            if kind is None:
                continue
            start = time.monotonic()
            ms = max(int(start * 1000), last_ms + 1)    # VIDEO mode needs rising timestamps
            last_ms = ms
            signs = self.read(kind, mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ms)
            with self.lock:
                if kind != self.kind:   # switched while reading: the reading belongs to the old kind
                    continue
                self.readings.append((start, signs))
                while self.readings[0][0] < start - SIGN_HOLD_TIME:
                    self.readings.popleft()
                self.n_readings += 1
                self.busy_time += time.monotonic() - start

    def read(self, kind, image, ms):
        """One reading with the model of that kind: the set of sign names it finds."""
        if kind == "hand":
            result = self.models["hand"].recognize_for_video(image, ms)
            return frozenset(hand[0].category_name for hand in result.gestures if hand)
        if kind == "pose":
            result = self.models["pose"].detect_for_video(image, ms)
            return frozenset({"Antlers"}) if any(is_antlers(p) for p in result.pose_landmarks) else frozenset()
        result = self.models["face"].detect_for_video(image, ms)
        return frozenset({"MouthOpen"}) if any(is_mouth_open(f) for f in result.face_blendshapes) else frozenset()

    def set_kind(self, kind):
        """Switch reading to a kind ("hand", "pose", "face") or off (None), as Game.sign_kind
        says. A switch forgets the readings, so a sign shown for one challenge never counts
        towards the next one."""
        with self.lock:
            if kind == self.kind:
                return
            self.kind = kind
            self.readings.clear()
        if kind is None: self.active.clear()
        else: self.active.set()

    def held(self, now):
        """The set of sign names that count as held at now (see the class's example)."""
        with self.lock:
            recent = [(t, signs) for t, signs in self.readings if t >= now - SIGN_HOLD_TIME]
        if len(recent) < SIGN_MIN_READINGS or now - recent[0][0] < SIGN_WATCH_TIME:
            return set()
        counts = collections.Counter(name for _, signs in recent for name in signs)
        return {name for name, n in counts.items() if n >= SIGN_HOLD_SHARE * len(recent)}

    def stats(self):
        """(readings, seconds spent recognising) since the last call."""
        with self.lock:
            result = (self.n_readings, self.busy_time)
            self.n_readings, self.busy_time = 0, 0.0
        return result

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1.0)
        if self.thread.is_alive():  # a recognition is still running: closing would pull its model away
            return
        for model in self.models.values():
            model.close()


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
    1. Check the code, open the window, start the video pipeline and the sign reader's thread.
    2. Loop: end the game on Esc / q or a finger held in the quit corner; look for markers in
       the newest grey frame, if there is a new one; wait up to
       LOOP_TIMEOUT for a frame to show; read the controller; act on held signs; send a
       request copy when due; print the rates every STATS_INTERVAL; draw the frame (or a black
       screen after NO_VIDEO_TIME without one) with the texts for this moment.
    """
    game = Game(parse_code(sys.argv[1:]))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print(f"game: code {game.code} ({len(game.code)} stations), requests to {ROBOT_ADDR[0]}:{ROBOT_ADDR[1]}", flush=True)
    print("hold BACK + press START = pass, hold BACK + press GUIDE = redraw", flush=True)
    print(f"stations: ArUco 4x4_50 markers {sorted(CHALLENGES)}, signs {SIGN_FOR_STATION}", flush=True)
    for path in MODELS.values():
        if not os.path.isfile(path): sys.exit(f"no model at {path} (INSTALL.md §3.6)")

    Gst.init(None)
    screen = Screen()
    pipeline = Gst.parse_launch(VIDEO_PIPELINE.format(w=screen.video_size[0], h=screen.video_size[1],
                                                      sw=SIGN_FRAME_SIZE[0], sh=SIGN_FRAME_SIZE[1]))
    show_sink = pipeline.get_by_name("show")
    detect_sink = pipeline.get_by_name("detect")
    if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        sys.exit("video pipeline did not start")
    signs = SignReader(pipeline.get_by_name("signs"))

    controller = Controller()
    markers = MarkerFilter()
    last_frame = -NO_VIDEO_TIME     # time.monotonic() of the last frame; starts as "no video"
    last_no_video_draw = 0.0
    is_video = None                 # for printing changes only
    quit_touch_at = None            # time.monotonic() when a finger went down in the quit corner, or None
    frames_shown = 0                # since the last stats line
    stats_start = time.monotonic()
    try:
        while True:
            for event in pygame.event.get():
                if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_q)):
                    return
                # The touchscreen's touches arrive as mouse button events
                if event.type == pygame.MOUSEBUTTONDOWN:
                    x, y = event.pos
                    is_corner = x < screen.width * QUIT_CORNER and y < screen.height * QUIT_CORNER
                    quit_touch_at = time.monotonic() if is_corner else None
                elif event.type == pygame.MOUSEBUTTONUP:
                    quit_touch_at = None
            if quit_touch_at is not None and time.monotonic() - quit_touch_at >= QUIT_HOLD_TIME:
                print("quit: finger held in the top left corner", flush=True)
                return

            sample = detect_sink.emit("try-pull-sample", 0)   # 0: do not wait, the show frame paces the loop
            if sample is not None:
                gray = frame_array(sample, 1)
                if gray is not None: game.markers_seen(markers.update(gray), time.monotonic())

            sample = show_sink.emit("try-pull-sample", int(LOOP_TIMEOUT * Gst.SECOND))
            controller.poll(game)
            now = time.monotonic()
            signs.set_kind(game.sign_kind(now))
            game.signs_held(signs.held(now), now)
            game.send_due(sock)

            if now - stats_start >= STATS_INTERVAL:
                n, busy = signs.stats()
                elapsed = now - stats_start
                per_reading = f", {1000 * busy / n:.0f} ms each" if n else " (no challenge on the screen)"
                print(f"video {frames_shown / elapsed:.1f} fps, signs {n / elapsed:.1f} readings/s{per_reading}", flush=True)
                frames_shown, stats_start = 0, now

            if sample is not None:
                frames_shown += 1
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
        signs.close()
        pipeline.set_state(Gst.State.NULL)
        pygame.quit()


if __name__ == "__main__":
    main()
