#!/bin/bash
# Builds ./samples: a small folder of duplicates for trying the app.
# Re-run any time (e.g. after testing "Move to Trash") to restore it.
# Files are sized for the default limits (videos >= 1 MB, images >= 100 KB,
# other files >= 1 MB); the "Small" folder holds duplicates below them, which
# a default scan should skip.
set -e
cd "$(dirname "$0")/.."
rm -rf samples && mkdir -p samples/Camera samples/Downloads "samples/Family Album" samples/Docs samples/Small samples/Damaged
S=samples
ff() { ffmpeg -v error -y "$@"; }
size() { wc -c < "$1" | tr -d ' '; }
# Git Bash on Windows has python, and a "python3" that only opens the Store
case "$(uname -s)" in MINGW* | MSYS*) PY=python ;; *) PY=python3 ;; esac
GRAIN="noise=alls=12:allf=t"      # film grain keeps the JPEGs/PNGs above 100 KB

# images: original, exact copy, resized PNG, HEIC, mirrored, and an unrelated one
ff -f lavfi -i testsrc2=size=2400x1800 -frames:v 1 -vf "$GRAIN" -q:v 2 "$S/Family Album/beach with mom.jpg"
cp "$S/Family Album/beach with mom.jpg" "$S/Downloads/IMG_4821.jpg"
ff -i "$S/Family Album/beach with mom.jpg" -vf scale=1200:900 "$S/Downloads/beach small.png"
if command -v sips >/dev/null; then     # macOS only; elsewhere the set has no HEIC copy
  sips -s format heic -Z 1800 "$S/Family Album/beach with mom.jpg" --out "$S/Camera/beach.heic" >/dev/null
fi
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
# the same size at over 1.5x the bitrate: the better copy of that part, so it stays
ff -ss 9 -t 19 -i "$S/Family Album/holiday trip.mp4" -c:v libx264 -g 50 -b:v 9000k "$S/Downloads/trip middle (high bitrate).mp4"
# the first 1.5 s cut off: every position-based sample shifts, so only
# "Find clips" (which aligns by time) catches it
ff -ss 1.5 -i "$S/Family Album/holiday trip.mp4" -c:v libx264 -g 50 -b:v 2500k "$S/Downloads/holiday trip (trimmed).mp4"
# three cuts of one 110 s recording, 0-60 s, 25-85 s and 50-110 s: each shares
# 35 s with the next, and parts 1 and 3 only 10 s, so they are linked only
# through part 2; none holds another, so all stay and are listed as one group
ff -f lavfi -i "mandelbrot=size=640x360:rate=25:start_scale=1,hue=h=t*5,noise=alls=6:allf=t" -t 110 -c:v libx264 -g 50 -b:v 900k -pix_fmt yuv420p "$S/Camera/concert.tmp.mp4"
ff -t 60 -i "$S/Camera/concert.tmp.mp4" -c:v libx264 -g 50 -b:v 900k "$S/Camera/concert part 1.mp4"
ff -ss 25 -t 60 -i "$S/Camera/concert.tmp.mp4" -c:v libx264 -g 50 -b:v 900k "$S/Downloads/concert part 2.mp4"
ff -ss 50 -i "$S/Camera/concert.tmp.mp4" -c:v libx264 -g 50 -b:v 900k "$S/Downloads/concert part 3.mp4"
rm "$S/Camera/concert.tmp.mp4"
# a different video, no duplicate
ff -f lavfi -i "life=size=640x480:rate=25:mold=10,format=yuv420p" -t 12 -c:v libx264 -b:v 1000k "$S/Camera/life.mp4"

# damaged copies, dated older so the keeper rule would otherwise prefer them:
# each must still match its original, but never be the copy kept
cut() { head -c $(( $(size "$1") * $3 / 100 )) "$1" > "$2"; }      # first $3 %
blot() { cp "$1" "$2"; head -c "$4" /dev/zero | tr '\0' '\377' |
         dd of="$2" bs=1 seek=$(( $(size "$1") * $3 / 100 )) conv=notrunc 2>/dev/null; }
ff -i "$S/Family Album/birthday party.mp4" -c copy -movflags +faststart "$S/Damaged/fs.tmp.mp4"
cut "$S/Damaged/fs.tmp.mp4" "$S/Damaged/party cut short.mp4" 93 && rm "$S/Damaged/fs.tmp.mp4"
blot "$S/Family Album/birthday party.mp4" "$S/Damaged/party glitch.mp4" 50 3000
cut "$S/Family Album/beach with mom.jpg" "$S/Damaged/beach half loaded.jpg" 97
blot "$S/Camera/bars.jpg" "$S/Damaged/bars glitch.jpg" 60 200
# AVI era (mpeg4/XVID + MP3): its damage shows only when every frame is decoded
ff -f lavfi -i testsrc2=duration=20:size=960x540:rate=25 -f lavfi -i "$(snd 500 1.3)" \
   -c:v mpeg4 -vtag XVID -q:v 4 -c:a libmp3lame -shortest "$S/Family Album/school play.avi"
ff -i "$S/Family Album/school play.avi" -c:v libx264 -b:v 1500k -c:a aac "$S/Downloads/school play.mp4"
blot "$S/Family Album/school play.avi" "$S/Damaged/school play glitch.avi" 50 3000
# every copy damaged: one is still listed as kept, and nothing is ticked
ff -f lavfi -i "cellauto=size=960x540:rate=25:rule=110,format=yuv420p" -t 20 -c:v libx264 -g 25 -b:v 1200k "$S/Damaged/ok.tmp.mp4"
blot "$S/Damaged/ok.tmp.mp4" "$S/Damaged/fireworks glitch.mp4" 40 3000
blot "$S/Damaged/ok.tmp.mp4" "$S/Damaged/fireworks glitch (1).mp4" 70 3000
rm "$S/Damaged/ok.tmp.mp4"
# TV-style .ts recordings: one joined mid-stream and stopped mid-frame (sound),
# one with damage mid-file. tools/verify_samples.py checks them
# (its own footage: testsrc2 draws the same picture at the same time in every
# file, so two cuts of it really are one recording)
ff -f lavfi -i "cellauto=size=1280x720:rate=25:rule=90,format=yuv420p" -t 30 -f lavfi -i "$(snd 620 1.1)" \
   -c:v libx264 -g 50 -c:a aac -shortest -f mpegts "$S/Camera/rec.tmp.ts"
z=$(size "$S/Camera/rec.tmp.ts")
tail -c +$(( (z / 20 / 188) * 188 + 1 )) "$S/Camera/rec.tmp.ts" | head -c $(( (z * 9 / 10 / 188) * 188 + 100 )) > "$S/Camera/match recording.ts"
rm "$S/Camera/rec.tmp.ts"
blot "$S/Camera/match recording.ts" "$S/Damaged/match recording glitch.ts" 50 3000
# its copies, a stream copy from the first keyframe and a re-encode: all three
# must group (frames are sampled after the .ts's lead-in)
k=$(ffprobe -v quiet -select_streams v:0 -show_entries packet=pts_time,flags -of csv=p=0 "$S/Camera/match recording.ts" | grep K | head -1 | awk -F, '{print $1}')
s=$(ffprobe -v quiet -show_entries format=start_time -of csv=p=0 "$S/Camera/match recording.ts")
# from its first keyframe, as remux tools cut, and short of the half-cut last frame
# (an MP4 with a broken last frame is flagged: only stream formats are let off)
ff -ss "$(awk -v k="$k" -v s="$s" 'BEGIN { printf "%f", k - s }')" -i "$S/Camera/match recording.ts" -t 15 -c copy "$S/Downloads/match recording.mp4"
ff -i "$S/Camera/match recording.ts" -vf scale=640:360 -c:v libx264 -b:v 600k -c:a aac "$S/Downloads/match recording (small).mp4"

# damage only in the soundtrack: 20 audio packets overwritten, the picture intact
cp "$S/Family Album/birthday party.mp4" "$S/Damaged/party bad sound.mp4"
"$PY" - "$S/Damaged/party bad sound.mp4" <<'PY'
import json, subprocess, sys
f = sys.argv[1]
out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                      "packet=pos,size", "-of", "json", f], capture_output=True, text=True).stdout
pk = json.loads(out)["packets"]
b = bytearray(open(f, "rb").read())
for p in pk[len(pk) // 2:len(pk) // 2 + 20]:
    pos, size = int(p["pos"]), int(p["size"])
    b[pos + 4:pos + size] = b"\xff" * (size - 4)
open(f, "wb").write(b)
PY
touch -t 202001010000 "$S/Damaged/"*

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
