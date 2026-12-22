#!/usr/bin/env bash
# edu-tutor 一键安装（Linux / 云主机 / 云电脑）
# 用法：bash 一键安装.sh --ledger "/path/to/学情台账"
set -u
cd "$(dirname "$0")" || exit 1

echo "================================================"
echo "  edu-tutor one-click install (Linux)"
echo "================================================"
echo

PY=""
for c in python3 python py; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done

if [ -z "$PY" ]; then
  echo "[STOP] 没找到 python3。"
  echo "       Debian/Ubuntu: apt install -y python3"
  exit 1
fi

echo "使用 Python: $PY"
echo
"$PY" scripts/install.py "$@"
rc=$?

echo
echo "================================================"
echo "  结束（退出码 $rc）。"
echo "  这一步只装好系统骨架；建定时、真机验收与恢复演练"
echo "  仍按《安装与升级指令》第 6-8 步和家长向导完成。"
echo "================================================"
exit $rc
