#!/bin/sh
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
python3 -I -B -X utf8 install.py
status=$?
if [ -t 0 ]; then
    printf '按回车关闭窗口…'
    read -r ignored
fi
exit "$status"
