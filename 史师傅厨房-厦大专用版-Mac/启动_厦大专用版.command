#!/bin/bash
set -e
printf '\033]0;史师傅厨房 · 厦大专用版\007'
echo "史师傅厨房 · 厦大专用版 ｜ 正在启动…"
cd "$(dirname "$0")"
if [[ -x runtime/bin/python3 ]]; then
  export SSL_CERT_FILE="$PWD/runtime/ssl/cacert.pem"
  exec "$PWD/runtime/bin/python3" -I -B -c 'import os,runpy,sys; sys.path.insert(0,os.getcwd()); runpy.run_path("DocuLab.py",run_name="__main__")' "$@"
fi
exec python3 -B DocuLab.py "$@"
