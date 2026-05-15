#!/bin/bash
set -e

cd "$(dirname "$0")"

if ! command -v pm2 &>/dev/null; then
  echo "[error] pm2가 설치되어 있지 않습니다. npm install -g pm2 로 설치하세요."
  exit 1
fi

# 이미 실행 중이면 재시작, 아니면 새로 시작
if pm2 list | grep -q "main"; then
  echo "[pm2] 기존 프로세스 재시작..."
  pm2 restart ecosystem.config.js
else
  echo "[pm2] 서버 시작..."
  pm2 start ecosystem.config.js
fi

pm2 save
pm2 status
