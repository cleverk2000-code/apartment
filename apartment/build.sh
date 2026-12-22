#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
B="$ANDROID_HOME/build-tools/35.0.0"
J="$ANDROID_HOME/platforms/android-35/android.jar"
mkdir -p out/classes
javac -encoding UTF-8 --release 8 -cp "$J" -d out/classes *.java
java -ea -cp out/classes local.apartment.check.Check
"$B/aapt2" compile --dir res -o out/res.zip
"$B/aapt2" link -I "$J" --manifest AndroidManifest.xml -o out/base.apk out/res.zip
cd out
"$B/d8" --min-api 28 --lib "$J" --output . classes/local/apartment/check/*.class
zip -q base.apk classes.dex
"$B/zipalign" -f 4 base.apk aligned.apk
keytool -genkeypair -keystore test.p12 -storepass android -alias test -keyalg RSA -validity 365 -dname CN=ApartmentTest
"$B/apksigner" sign --ks test.p12 --ks-pass pass:android --out Apartment-test.apk aligned.apk
"$B/apksigner" verify Apartment-test.apk
