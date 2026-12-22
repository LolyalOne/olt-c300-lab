#!/bin/sh
mkdir -p /flash /flash/img /flash/cfg /flash/data /system/img /system/data /var/run
/usr/bin/qemu-ppc-static -cpu e500v2 /bin/appver > /tmp/out 2> /tmp/err &
PID=$!
sleep 15
echo "=== PORTS ==="
netstat -tulpn 2>/dev/null || true
echo "=== STDOUT ==="
tail -n 60 /tmp/out
echo "=== TESTE PORTA 10002 ==="
(sleep 1; echo ""; sleep 1; echo "help"; sleep 1) | nc 127.0.0.1 10002 2>&1 | head -n 30 || true
kill -9 $PID 2>/dev/null || true
