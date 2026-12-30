#!/bin/zsh
cd ~/Downloads/BlinkIt_Hotwheels_Bot-main
pkill -f monitor.py 2>/dev/null
nohup caffeinate -s ./venv/bin/python monitor.py >> bot.log 2>&1 &
echo "Bot started in background (writing to bot.log)"
./venv/bin/python web_dashboard.py
