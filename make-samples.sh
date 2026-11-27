#!/bin/bash
# Builds ./samples: a small folder of duplicates for trying the app.
# Re-run any time (e.g. after testing "Move to Trash") to restore it.
set -e
cd "$(dirname "$0")"
rm -rf samples && mkdir -p samples/Camera samples/Downloads "samples/Family Album" samples/Docs
S=samples
ff() { ffmpeg -v error -y "$@"; }

# images: original, exact copy, resized PNG, HEIC, mirrored, and an unrelated one
ff -f lavfi -i testsrc2=size=1600x1200 -frames:v 1 "$S/Family Album/beach with mom.jpg"
cp "$S/Family Album/beach with mom.jpg" "$S/Downloads/IMG_4821.jpg"
ff -i "$S/Family Album/beach with mom.jpg" -vf scale=800:600 "$S/Downloads/beach small.png"
sips -s format heic -Z 1200 "$S/Family Album/beach with mom.jpg" --out "$S/Camera/beach.heic" >/dev/null
ff -i "$S/Family Album/beach with mom.jpg" -vf hflip "$S/Camera/beach mirrored.jpg"
ff -f lavfi -i mandelbrot=size=1200x900 -frames:v 1 "$S/Family Album/fractal.jpg"
ff -f lavfi -i smptehdbars=size=1280x720 -frames:v 1 "$S/Camera/bars.jpg"
ff -i "$S/Camera/bars.jpg" -q:v 12 "$S/Downloads/bars (1).jpg"

# videos: moving footage with a varying soundtrack
snd() { echo "sine=f=$1:d=20,volume='0.2+0.8*abs(sin(t*$2))':eval=frame"; }
ff -f lavfi -i testsrc=duration=20:size=1280x720:rate=25 -f lavfi -i "$(snd 440 0.9)" \
   -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest "$S/Family Album/birthday party.mp4"
# re-encoded smaller, same sound -> ticked
ff -i "$S/Family Album/birthday party.mp4" -vf scale=640:360 -c:v libx264 -crf 30 -c:a aac "$S/Downloads/video_2231.mp4"
# mirrored copy, same sound -> ticked
ff -i "$S/Family Album/birthday party.mp4" -vf hflip -c:v libx264 -crf 28 -c:a aac "$S/Camera/party flipped.mov"
# same picture, different soundtrack -> low sound match, left unticked
ff -i "$S/Family Album/birthday party.mp4" -f lavfi -i "$(snd 300 2.7)" -map 0:v -map 1:a \
   -c:v libx264 -crf 26 -c:a aac -shortest "$S/Downloads/party new music.mp4"
# a different video, no duplicate
ff -f lavfi -i "life=size=640x480:rate=25:mold=10,format=yuv420p" -t 12 -c:v libx264 "$S/Camera/life.mp4"

# plain files
echo "Shopping list: milk, eggs, bread" > "$S/Docs/list.txt"
cp "$S/Docs/list.txt" "$S/Docs/list copy.txt"
cp "$S/Docs/list.txt" "$S/Downloads/list (2).txt"
echo "samples ready: $(find "$S" -type f | wc -l | tr -d ' ') files in $(pwd)/$S"
