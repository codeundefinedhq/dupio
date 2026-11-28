#!/bin/bash
# Builds scratch/clipset/ (clips of one 2 min video, cut the way they come) and
# scratch/clipset-trim/ (a keeper trimmed shorter than the copy it replaces).
# tools/verify_clips.py checks what the scanner finds in both.
set -e
cd "$(dirname "$0")/.."
# fixed seeds and bitexact output: the same bytes on every run, so results compare
# between runs (random noise once made one clip come and go). Not gradients: its
# seed=4 still gives other frames each run (ffmpeg 8.1)
ff() { ffmpeg -v error -y -fflags +bitexact "${@:1:$#-1}" -flags +bitexact "${@: -1}"; }
mkdir -p scratch/clipset scratch/clipset-trim
cd scratch/clipset
# 20 scenes of 6 s from different sources, so it has scene cuts
srcs=("testsrc2=size=1280x720:rate=25" "mandelbrot=size=1280x720:rate=25:start_scale=2" "cellauto=size=1280x720:rate=25:rule=30:seed=1"
      "life=size=1280x720:rate=25:mold=8:seed=2" "smptehdbars=size=1280x720:rate=25" "mandelbrot=size=1280x720:rate=25:start_x=-0.75:start_y=0.1"
      "testsrc=size=1280x720:rate=25" "rgbtestsrc=size=1280x720:rate=25" "cellauto=size=1280x720:rate=25:rule=110:seed=3" "mandelbrot=size=1280x720:rate=25:start_x=-1.25:start_y=0.05")
rm -f list.txt
for i in $(seq 0 19); do s=${srcs[$((i % 10))]}
  ff -f lavfi -i "$s" -t 6 -vf "hue=h=$((i*37)),noise=alls=4:allf=t:all_seed=$((i+1)),drawbox=x=$((i*50)):y=$((i*20)):w=200:h=120:color=0x$(printf '%02x%02x%02x' $((i*12)) $((255-i*12)) $((i*7))):t=fill,format=yuv420p" -c:v libx264 -crf 18 seg$i.mp4 &
  echo "file seg$i.mp4" >> list.txt; done
wait
ff -f concat -i list.txt -f lavfi -i "sine=f=300:d=120,volume='0.2+0.8*abs(sin(t*0.6))':eval=frame" -map 0:v -map 1:a -c:v libx264 -crf 20 -c:a aac -shortest long.mp4
rm -f seg*.mp4 list.txt
cut() { ff -ss $1 -t $2 -i long.mp4 $3 "$4"; }
cut 30 20 "-c:v libx264 -crf 23 -c:a aac" c1_plain.mp4 &
cut 47 15 "-vf scale=640:360 -c:v libx264 -g 300 -c:a aac" c2_small_sparse_keys.mp4 &
cut 70 12 "-vf hflip -c:v libx264 -c:a aac" c3_mirrored.mp4 &
cut 85 25 "-vf scale=1280:540,pad=1280:720:0:90 -c:v libx264 -c:a aac" c4_letterbox.mp4 &
cut 10 9 "-c:v libx264 -c:a aac" c5_short_9s.mp4 &
cut 52 18 "-vf eq=brightness=0.06:saturation=1.3 -c:v libx264 -c:a aac" c6_colour.mp4 &
cut 95 14 "-vf crop=iw*0.9:ih*0.9,scale=1280:720 -c:v libx264 -c:a aac" c7_crop.mp4 &
cut 3 16 "-c:v libx264 -g 25 -bf 0 -c:a aac" c8_dense_keys.mp4 &
# the long video's own copy, smaller and mirrored, and a clip cut from that copy
ff -i long.mp4 -vf "scale=960:540,hflip" -c:v libx264 -crf 24 -c:a aac long_copy_mirrored.mp4
wait
ff -ss 60 -t 20 -i long_copy_mirrored.mp4 -c:v libx264 -c:a aac c9_from_the_copy.mp4
cd ../clipset-trim
ff -t 60 -i ../clipset/long.mp4 -vf scale=640:360 -c:v libx264 -crf 30 -g 50 -c:a aac full_small.mp4 &
ff -ss 1 -t 59 -i ../clipset/long.mp4 -c:v libx264 -crf 18 -g 50 -c:a aac trimmed_sharp.mp4
ff -ss 10 -t 20 -i trimmed_sharp.mp4 -vf scale=960:540 -c:v libx264 -crf 26 -g 50 -c:a aac clip_of_keeper.mp4
wait
