#!/bin/sh
set -e
mkdir -p /flash /flash/img /flash/cfg /flash/data /system/img /system/data /var/run /run/sshd

rm -f /tmp/smxa.sock
tmux -S /tmp/smxa.sock new-session -d -s smxa "/usr/bin/qemu-ppc-static -cpu e500v2 /bin/appver"
sleep 1
chmod 777 /tmp/smxa.sock
tmux -S /tmp/smxa.sock server-access -a zte

exec /usr/sbin/sshd -D -e
