#!/bin/zsh
# Qoder 写的自定义 WS 客户端：声明 drive 权限，真截屏+真注入（TCC 主体=Terminal）
LOG=/tmp/freefall_drive_ws.log
PY=/Applications/Freefall.app/Contents/Resources/brain/python/bin/python
echo "== freefall drive WS 单发测试 $(date +%T) =="
if pgrep -f "freefall_drive_ws[.]py" >/dev/null; then
  echo "已有客户端在跑，拒绝双开（会互相挤爆采集队列）："; pgrep -fl "freefall_drive_ws[.]py"
else
echo "跑起来后手离开鼠标键盘；双 Esc 急停；关此终端窗口 = 中止"
echo ""
"$PY" /tmp/freefall_drive_ws.py "打开 Chrome 访问 baidu.com，页面加载后点击页面正中间的搜索框，输入 Porry 并按回车搜索" 2>&1 | tee "$LOG"
fi
echo ""
echo "== 结束，日志: $LOG =="
