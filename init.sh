#!/usr/bin/env bash
# 初始化 hooks 回報（Linux）：註冊三家 hooks、複製 report.py 到
# ~/.turmo/、~/.turmo-report.ini 不存在時從範本建立。重複跑安全，
# 也是 hooks 更新方式（report.py 有新版時重跑這支）。
# 用法：bash init.sh
set -e
cd "$(dirname "$0")"
python3 hooks/init_hooks.py
