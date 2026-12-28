#!/usr/bin/env bash
cd "$(dirname "$0")"; mkdir -p clips; cd clips; F="ffmpeg -v error -y"
src() { echo "-f lavfi -i testsrc2=s=$1:r=30:d=$2 -f lavfi -i sine=frequency=440:duration=$2"; }
$F $(src 1280x720 10) -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -metadata location="+37.5665+126.9780/" -metadata location-eng="+37.5665+126.9780/" -movflags +faststart loc.mp4
$F $(src 1920x1080 60) -c:v libx264 -preset ultrafast -pix_fmt yuv420p -g 30 -c:a aac -movflags +faststart ok1080.mp4
$F $(src 3840x2160 30) -c:v libx265 -preset ultrafast -tag:v hvc1 -pix_fmt yuv420p -x265-params "keyint=30:log-level=error" -b:v 5M -c:a aac part4k.mp4
$F -stream_loop 39 -i part4k.mp4 -c copy 4k20m.mp4; rm part4k.mp4
$F $(src 1920x1080 30) -c:v libx264 -preset ultrafast -crf 30 -pix_fmt yuv420p -g 300 -sc_threshold 0 -c:a aac partgop.mp4
$F -stream_loop 19 -i partgop.mp4 -c copy gop10s.mp4; rm partgop.mp4
$F $(src 1920x1080 180) -c:v libx264 -preset ultrafast -crf 30 -pix_fmt yuv420p -g 999999 -sc_threshold 0 -c:a aac onekey.mp4
$F $(src 7680x4320 1) -c:v libx265 -preset ultrafast -tag:v hvc1 -pix_fmt yuv420p -x265-params log-level=error 8k.mp4
$F $(src 128x3840 5) -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac tall.mp4
$F -f lavfi -i testsrc2=s=640x360:r=30 -frames:v 1 -c:v libx264 -pix_fmt yuv420p oneframe.mp4
$F -f lavfi -i sine=frequency=440:duration=10 -c:a aac audio.mp4
$F $(src 640x360 10) -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -movflags frag_keyframe+empty_moov frag.mp4
$F $(src 640x360 5) -c:v libvpx-vp9 -deadline realtime -c:a libopus clip.webm
$F $(src 640x360 5) -c:v mpeg2video -c:a mp2 old.mkv
python3 - <<'P'
import os, random
random.seed(7); ok = open("ok1080.mp4", "rb").read()
open("cuthalf.mp4", "wb").write(ok[:len(ok) // 2])
open("cut5.mp4", "wb").write(ok[:len(ok) // 20])
bad = bytearray(ok); start = ok.index(b"mdat") + 4
for _ in range(len(ok) // 200): bad[random.randrange(start, len(bad))] = random.randrange(256)
open("flipped.mp4", "wb").write(bad)
hole = bytearray(ok); mid = len(ok) // 3; hole[mid:2 * mid] = bytes(mid); open("zeroed.mp4", "wb").write(hole)
head = bytearray(ok); moov = ok.index(b"moov")
for _ in range(400): head[random.randrange(moov + 4, start - 4)] = random.randrange(256)
open("badindex.mp4", "wb").write(head)
open("random.mp4", "wb").write(random.randbytes(5_000_000)); open("empty.mp4", "wb").write(b""); open("text.mp4", "wb").write("영상이 아님".encode() * 100)
P
$F $(src 1280x720 10) -c:v libx264 -preset ultrafast -pix_fmt yuv420p tail.mp4 && head -c $(($(stat -c %s tail.mp4) - 3000)) tail.mp4 > nomoov.mp4; rm tail.mp4
ls -la
