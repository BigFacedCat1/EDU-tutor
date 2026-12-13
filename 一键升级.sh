#!/usr/bin/env bash
# edu-tutor 一键升级（Linux / 云主机 / 云电脑）
# 用法：bash 一键升级.sh            # 全自动：自己找包、找已装目录、找台账
#      bash 一键升级.sh --dry-run  # 只预演
set -u
cd "$(dirname "$0")" || exit 1

echo "================================================"
echo "  edu-tutor one-click upgrade (Linux)"
echo "================================================"
echo

PY=""
for c in python3 python py; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done

if [ -z "$PY" ]; then
  echo "[STOP] 没找到 python3。"
  echo "       Debian/Ubuntu: apt install -y python3"
  echo "       其它系统请装好 python3 再跑本脚本。"
  exit 1
fi

echo "使用 Python: $PY"
echo
"$PY" scripts/upgrade.py "$@"
rc=$?

echo
echo "================================================"
echo "  结束（退出码 $rc）。报告见上；"
echo "  交接单在 学情台账/_升级交接-*.md"
echo "================================================"
exit $rc
