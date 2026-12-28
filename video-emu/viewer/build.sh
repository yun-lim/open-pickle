#!/usr/bin/env bash
# SDK 의 도구만으로 작은 앱을 만든다.
set -e; cd "$(dirname "$0")"; T=$(ls -d $ANDROID_HOME/build-tools/* | sort -V | tail -1); J=$(ls -d $ANDROID_HOME/platforms/android-3[0-9] | sort -V | tail -1)/android.jar
rm -rf out; mkdir -p out/c; $T/aapt2 link -o out/a.apk -I $J --manifest AndroidManifest.xml
javac -nowarn -source 11 -target 11 -cp $J -d out/c src/test/viewer/Main.java 2>/dev/null; $T/d8 --min-api 26 --lib $J --output out out/c/test/viewer/*.class
(cd out && zip -q a.apk classes.dex); $T/zipalign -f 4 out/a.apk out/b.apk
keytool -genkeypair -keystore out/k.jks -storepass android -keypass android -alias k -keyalg RSA -dname CN=t > /dev/null 2>&1
$T/apksigner sign --ks out/k.jks --ks-pass pass:android --out viewer.apk out/b.apk; ls -la viewer.apk
