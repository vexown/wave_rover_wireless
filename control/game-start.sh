#!/bin/bash
# Starts the treasure hunt from the ground station's desktop icon (INSTALL.md §3.6), without
# a terminal: game.py with the game venv's Python, the padlock code from its code file, and
# everything it prints written to ~/game-logs/<date>_<time>.log for reading afterwards.
mkdir -p ~/game-logs
exec ~/game-venv/bin/python3 "$(dirname "$(readlink -f "$0")")/game.py" > ~/game-logs/"$(date +%F_%H%M%S)".log 2>&1
