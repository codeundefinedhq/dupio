#!/bin/bash
# Builds scratch/clipset/ (clips of one 2 min video, cut the way they come) and
# scratch/clipset-trim/ (a keeper trimmed shorter than the copy it replaces).
# scratch/clipset-offcentre/ (crops away from the centre, found by their sound),
# scratch/clipset-reframe/ (the whole video re-cut to 9:16 or square),
# scratch/clipset-fewkeys/ (silent clips with one or two keyframes, read in full),
# scratch/clipset-twohomes/ (a clip of a sharp video that a longer, blurrier video also holds).
# tools/verify_clips.py checks what the scanner finds in both.
set -e
cd "$(dirname "$0")/.."
# fixed seeds and bitexact output: the same bytes on every run, so results compare
# between runs (random noise once made one clip come and go). Not gradients: its
# seed=4 still gives other frames each run (ffmpeg 8.1)
ff() { ffmpeg -v error -y -fflags +bitexact "${@:1:$#-1}" -flags +bitexact "${@: -1}"; }
mkdir -p scratch/clipset scratch/clipset-trim scratch/clipset-offcentre scratch/clipset-reframe scratch/clipset-fewkeys scratch/clipset-twohomes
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
# the test video's picture with sound that never repeats (bursts of pink noise at
# drifting times): a periodic tone could be placed anywhere
cd ../clipset-offcentre
ff -i ../clipset/long.mp4 -f lavfi -i "anoisesrc=d=120:c=pink:seed=7,volume='0.05+0.95*between(mod(t*1.7+3*sin(t*0.37),2.3),0,0.8)':eval=frame" \
  -map 0:v -map 1:a -c:v copy -c:a aac -shortest long.mp4
cut() { ff -ss $1 -t $2 -i long.mp4 -vf "$3" -c:v libx264 -c:a aac "$4"; }
cut 50 14 "crop=iw*0.9:ih*0.9:0:0,scale=1280:720" o1_crop10_corner.mp4 &
cut 20 15 "crop=iw*0.85:ih*0.85:iw*0.15:ih*0.15,scale=1280:720" o2_crop15_other_corner.mp4 &
cut 64 12 "crop=iw*0.8:ih*0.8:iw*0.04:ih*0.15,scale=960:540" o3_crop20_offcentre_small.mp4 &
cut 33 16 "crop=iw*0.9:ih*0.9:0:ih*0.05,hflip,scale=1280:720" o4_crop10_left_mirrored.mp4 &
cut 88 14 "crop=iw*0.7:ih*0.7:iw*0.25:ih*0.05,scale=1280:720" o5_crop30_offcentre.mp4 &
cut 6 14 "crop=ih*9/16:ih:iw*0.6:0,scale=720:1280" o6_vertical_9x16.mp4 &
cut 100 13 "crop=ih*0.9:ih*0.9:iw*0.1:ih*0.05,scale=720:720" o7_square.mp4 &
wait
# not clips of long.mp4: other footage with the same sound, and an off-centre crop whose sound was replaced
ff -ss 40 -t 14 -i long.mp4 -f lavfi -i "testsrc2=size=1280x720:rate=25" -map 1:v -map 0:a -t 14 -c:v libx264 -c:a aac x1_same_sound_other_picture.mp4 &
ff -ss 75 -t 14 -i long.mp4 -f lavfi -i "sine=f=440:d=14" -map 0:v -map 1:a -vf "crop=iw*0.9:ih*0.9:0:0,scale=1280:720" -c:v libx264 -c:a aac x2_crop_new_sound.mp4 &
wait
cd ../clipset-reframe
cp ../clipset-offcentre/long.mp4 .
ff -i long.mp4 -vf "crop=ih*9/16:ih:iw*0.3:0,scale=720:1280" -c:v libx264 -crf 26 -c:a aac r1_reel_9x16.mp4 &
ff -i long.mp4 -vf "crop=ih:ih:iw*0.2:0,scale=720:720" -c:v libx264 -crf 26 -c:a aac r2_square.mp4 &
wait
# no sound, so only their pictures can place them; over the 1 MB --min-size
cd ../clipset-fewkeys
cp ../clipset/long.mp4 .
ff -ss 40 -t 8 -i long.mp4 -an -c:v libx264 -crf 14 -x264-params keyint=300:scenecut=0 k1_8s_one_key.mp4 &
ff -ss 75 -t 15 -i long.mp4 -an -vf scale=960:540 -c:v libx264 -x264-params keyint=200:scenecut=0 k2_15s_two_keys.mp4 &
ff -ss 101 -t 7 -i long.mp4 -an -vf hflip -c:v libx264 -crf 12 -x264-params keyint=300:scenecut=0 k3_7s_one_key_mirrored.mp4 &
wait
# a plain copy of part of source.mp4; wider.mp4 holds the same footage, longer but
# smaller, so the clip is sharper than it: the clip belongs to source.mp4
cd ../clipset-twohomes
# silent: cutting long.mp4's AAC mid-stream leaves broken audio, which the damage check rejects
ff -ss 20 -t 30 -i ../clipset/long.mp4 -an -c:v libx264 -crf 20 -g 50 source.mp4
ff -ss 20 -t 60 -i ../clipset/long.mp4 -an -vf scale=640:360 -c:v libx264 -crf 26 -g 50 wider.mp4 &
ff -ss 8 -t 12 -i source.mp4 -an -c:v libx264 -crf 20 -g 50 piece.mp4 &
wait
