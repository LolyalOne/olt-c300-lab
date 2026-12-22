#!/bin/sh
mkdir -p /flash /flash/img /flash/cfg /flash/data /system/img /system/data /var/run
/usr/bin/qemu-ppc-static -cpu e500v2 /kshell > /tmp/kshell_out 2> /tmp/kshell_err &
sleep 1
echo "=== PORTS AFTER KSHELL ==="
netstat -tulpn 2>/dev/null || true
timeout 10 /usr/bin/qemu-ppc-static -cpu e500v2 /bin/appver > /tmp/app_out 2> /tmp/app_err
echo "=== KSHELL_OUT ==="
head -n 30 /tmp/kshell_out
echo "=== KSHELL_ERR ==="
head -n 20 /tmp/kshell_err
echo "=== APP_OUT (first 40) ==="
head -n 40 /tmp/app_out
echo "=== APP_OUT (last 20) ==="
tail -n 20 /tmp/app_out
