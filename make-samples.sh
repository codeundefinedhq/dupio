#!/bin/bash
# Builds ./samples: a small folder of duplicates for trying the app.
# Re-run any time (e.g. after testing "Move to Trash") to restore it.
# Files are sized for the default limits (videos >= 1 MB, images >= 100 KB,
# other files >= 1 MB); the "Small" folder holds duplicates below them, which
# a default scan should skip.
set -e
cd "$(dirname "$0")"
rm -rf samples && mkdir -p samples/Camera samples/Downloads "samples/Family Album" samples/Docs samples/Small
S=samples
ff() { ffmpeg -v error -y "$@"; }
GRAIN="noise=alls=12:allf=t"      # film grain keeps the JPEGs/PNGs above 100 KB

# images: original, exact copy, resized PNG, HEIC, mirrored, and an unrelated one
ff -f lavfi -i testsrc2=size=2400x1800 -frames:v 1 -vf "$GRAIN" -q:v 2 "$S/Family Album/beach with mom.jpg"
cp "$S/Family Album/beach with mom.jpg" "$S/Downloads/IMG_4821.jpg"
ff -i "$S/Family Album/beach with mom.jpg" -vf scale=1200:900 "$S/Downloads/beach small.png"
sips -s format heic -Z 1800 "$S/Family Album/beach with mom.jpg" --out "$S/Camera/beach.heic" >/dev/null
ff -i "$S/Family Album/beach with mom.jpg" -vf hflip -q:v 2 "$S/Camera/beach mirrored.jpg"
ff -f lavfi -i mandelbrot=size=2000x1500 -frames:v 1 -vf "$GRAIN" -q:v 2 "$S/Family Album/fractal.jpg"
ff -f lavfi -i smptehdbars=size=1920x1080 -frames:v 1 -vf "$GRAIN" -q:v 2 "$S/Camera/bars.jpg"
ff -i "$S/Camera/bars.jpg" -q:v 5 "$S/Downloads/bars (1).jpg"

# videos: moving footage with a varying soundtrack
snd() { echo "sine=f=$1:d=20,volume='0.2+0.8*abs(sin(t*$2))':eval=frame"; }
ff -f lavfi -i testsrc=duration=20:size=1280x720:rate=25 -f lavfi -i "$(snd 440 0.9)" \
   -c:v libx264 -b:v 1500k -pix_fmt yuv420p -c:a aac -shortest "$S/Family Album/birthday party.mp4"
# re-encoded smaller, same sound -> ticked
ff -i "$S/Family Album/birthday party.mp4" -vf scale=640:360 -c:v libx264 -b:v 600k -c:a aac "$S/Downloads/video_2231.mp4"
# mirrored copy, same sound -> ticked
ff -i "$S/Family Album/birthday party.mp4" -vf hflip -c:v libx264 -b:v 1000k -c:a aac "$S/Camera/party flipped.mov"
# same picture, different soundtrack -> low sound match, left unticked
ff -i "$S/Family Album/birthday party.mp4" -f lavfi -i "$(snd 300 2.7)" -map 0:v -map 1:a \
   -c:v libx264 -b:v 1000k -c:a aac -shortest "$S/Downloads/party new music.mp4"
# a 30 s moving video and a 12 s clip cut from it -> found only with "Find clips"
ff -f lavfi -i "mandelbrot=size=960x540:rate=25,noise=alls=6:allf=t" -t 30 -c:v libx264 -g 50 -b:v 2500k -pix_fmt yuv420p "$S/Family Album/holiday trip.mp4"
ff -ss 10 -t 12 -i "$S/Family Album/holiday trip.mp4" -c:v libx264 -g 50 -b:v 2500k "$S/Downloads/trip highlight.mp4"
# a different video, no duplicate
ff -f lavfi -i "life=size=640x480:rate=25:mold=10,format=yuv420p" -t 12 -c:v libx264 -b:v 1000k "$S/Camera/life.mp4"

# plain files over 1 MB
seq 1 200000 | sed 's/^/Shopping list line /' > "$S/Docs/list.txt"
cp "$S/Docs/list.txt" "$S/Docs/list copy.txt"
cp "$S/Docs/list.txt" "$S/Downloads/list (2).txt"

# below the default limits: skipped unless the limits are lowered
ff -f lavfi -i testsrc2=size=320x240 -frames:v 1 "$S/Small/icon.jpg"
cp "$S/Small/icon.jpg" "$S/Small/icon copy.jpg"
ff -f lavfi -i testsrc=duration=3:size=160x120:rate=25 -c:v libx264 "$S/Small/tiny clip.mp4"
cp "$S/Small/tiny clip.mp4" "$S/Small/tiny clip (1).mp4"
echo "hello" > "$S/Small/note.txt"; cp "$S/Small/note.txt" "$S/Small/note copy.txt"

echo "samples ready: $(find "$S" -type f | wc -l | tr -d ' ') files in $(pwd)/$S"
find "$S" -type f -exec ls -l {} + | awk '{printf "%9d  %s\n", $5, substr($0, index($0,$9))}' | sort -k2
