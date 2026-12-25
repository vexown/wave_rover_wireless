#!/bin/bash
# Air-side FPV camera capture -> H.264 -> RTP -> wfb-ng drone video (UDP 5602).
# Deploy to the RPi4B as ~/cam.sh (chmod +x). See INSTALL.md §6.5 / §7.
#
# Why H.264: raw 720p30 video is ~330 Mbps, far too much for the radio link. H.264
# sends mostly the differences between frames, so it fits in a few Mbps. The RPi4B
# encodes it in hardware, which leaves the CPU nearly free; it has no H.265 encoder.
# MJPEG (each frame a separate JPEG) would need several times more data. The GS
# (play.sh) expects H.264 too, so changing the codec means changing both sides.
#
# Explanation of some of the command options used below:
#   --rotation 180 : (Camera Module 3 (IMX708) is mounted upside-down on the robot)
#   --inline       : repeat SPS/PPS before every keyframe. These are the small
#                    H.264 headers (resolution, profile, coding settings) a decoder needs before
#                    it can show anything. By default they are sent only once, at the start, so
#                    a GS that starts later or loses those packets would get no picture.
#   --intra 30     : keyframe (complete picture) every 30 frames, ~1s @30fps.
#                    With SPS/PPS, this is what lets the GS join or recover within about 1 s.
#   --autofocus-mode manual : fixed focus. Without this option the continuous AF re-scans every time the
#                             view changes, so the picture is soft while driving and for ~1 s after a stop.
#   --lens-position :   in dioptres (1/m), so 1.0 = sharpest at 1 m. Picked by a
#                       driving test: far side of a room sharp, a 5 cm ArUco marker still
#                       detected at ~20 cm; small text closer than that is soft.
#   config-interval=1 : same job as --inline, but done by rtph264pay (the step that
#                       cuts the video into RTP network packets): it adds SPS/PPS
#                       at a keyframe if none were sent for 1 s. Normally --inline
#                       already covers this; kept as a cheap safety net.
#   udpsink sync=false : send packets immediately. With the default sync=true,
#                        udpsink paces buffers to h264parse's idealized-30fps timestamps; the real
#                        camera runs a hair slower, so the wait grows -> latency creeps to ~1s
#                        (rpicam-vid ends up blocked in pipe_write). Added as a fix to latency issues.
set -e

WIDTH=1280
HEIGHT=720
FPS=30
BITRATE=4000000   # 4 Mbps; tune later for the RF link
LENS=1.0          # dioptres, see above

rpicam-vid -t 0 --nopreview --rotation 180 \
  --autofocus-mode manual --lens-position "$LENS" \
  --width "$WIDTH" --height "$HEIGHT" --framerate "$FPS" \
  --codec h264 --inline --intra "$FPS" --bitrate "$BITRATE" \
  -o - \
| gst-launch-1.0 -q -e fdsrc fd=0 \
  ! h264parse \
  ! rtph264pay config-interval=1 pt=96 \
  ! udpsink host=127.0.0.1 port=5602 sync=false
