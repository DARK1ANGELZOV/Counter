#!/bin/sh
# Full rebuild of the 60-second film: timeline → frames → soundtrack → MP4.
set -e
cd /opt/prilavok-video/algo
/opt/prilavok/.venv/bin/python render.py all 8
/opt/prilavok-voice/.venv/bin/python audio.py
../ffmpeg -v error -y -framerate 30 -i frames/f_%05d.jpg -i mix.wav \
  -vf 'scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p' -color_range tv -colorspace bt709 \
  -color_primaries bt709 -color_trc bt709 -c:v libx264 -preset slow -crf 17 -profile:v high -c:a aac -b:a 192k \
  -shortest -movflags +faststart prilavok_algo_60s.mp4
ls -la prilavok_algo_60s.mp4
