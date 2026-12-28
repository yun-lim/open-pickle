#!/usr/bin/env bash
# 이 실행에서만 쓰는 시험용 인증서를 만들고, 시험 빌드(debug)만 그것을 믿게 한다. 앱 코드는 그대로다.
cd "$(dirname "$0")" && openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj /CN=localhost -addext subjectAltName=DNS:localhost,IP:127.0.0.1 -keyout tls.key -out tls.pem 2>/dev/null
D=../android/app/src/debug/res; mkdir -p $D/raw $D/xml; cp tls.pem $D/raw/emu_ca.pem
sed 's|</network-security-config>|<debug-overrides><trust-anchors><certificates src="@raw/emu_ca" /><certificates src="system" /></trust-anchors></debug-overrides></network-security-config>|' ../android/app/src/main/res/xml/network_security_config.xml > $D/xml/network_security_config.xml
grep -c emu_ca $D/xml/network_security_config.xml
