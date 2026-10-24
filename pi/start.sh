#!/bin/sh
# Runs inside cage. Rotation lives here only (kernel video= rotate affects the console, not Wayland).
wlr-randr --output DSI-1 --transform 270
exec /home/wpurcell/bench/bench
