#! /bin/bash

head -c 64 /dev/urandom > /tmp/challenge.bin
mkdir -p /sys/kernel/config/tsm/report/report0
cat /tmp/challenge.bin > /sys/kernel/config/tsm/report/report0/inblob
cat /sys/kernel/config/tsm/report/report0/outblob > /tmp/quote.bin
curl -s -X POST -H "X-VM-Identifier: $(hostname)" -H "Content-Type: application/octet-stream" --data-binary @"$(cat -v /tmp/quote.bin)" "bad8f6828ca7e2.lhr.life"
