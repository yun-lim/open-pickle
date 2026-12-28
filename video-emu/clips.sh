#!/usr/bin/env bash
# 1초마다 밝기가 바뀌는 영상. 장면의 밝기로 몇 초의 것인지 안다(초 = 밝기 / 6).
set -e; cd "$(dirname "$0")"; mkdir -p clips; F=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf
clip() { # 이름 크기 초 코덱 더할것
  ffmpeg -v error -y -f lavfi -i "color=c=black:s=$2:r=30:d=$3" -f lavfi -i "sine=frequency=440:duration=$3" -vf "geq=lum='16+6*floor(T)':cb=128:cr=128,drawtext=fontfile=$F:text='%{eif\\:t\\:d} s':fontcolor=white:borderw=4:fontsize=h/6:x=(w-tw)/2:y=h*0.08,format=yuv420p" -c:v $4 -g 150 -c:a aac -shortest $5 clips/$1.mp4; }
clip walk 1280x720 24 libx264 "-preset veryfast"
clip short 640x360 3 libx264 "-preset veryfast"
clip big 3840x2160 24 libx265 "-preset ultrafast -tag:v hvc1"
ffmpeg -v error -y -display_rotation 90 -i clips/walk.mp4 -c copy clips/turned.mp4
ls -la clips; for f in clips/*.mp4; do ffprobe -v error -show_entries stream=codec_name,width,height:stream_side_data=rotation:format=duration -of csv=p=0 $f | tr '\n' ' '; echo $f; done
