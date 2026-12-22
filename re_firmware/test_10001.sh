#!/bin/sh
mkdir -p /flash /system/img /system/data /var/run
(sleep 5; printf "help\n"; sleep 2; printf "?\n"; sleep 2; printf "show version\n"; sleep 2) | nc -l -p 10001 > /tmp/from_olt 2>&1 &
sleep 0.5
timeout 13 /usr/bin/qemu-ppc-static -cpu e500v2 /bin/appver > /tmp/stdout 2>&1
echo "=== FROM_OLT_10001 ==="
head -n 50 /tmp/from_olt
echo "=== STDOUT_TAIL ==="
tail -n 30 /tmp/stdout
