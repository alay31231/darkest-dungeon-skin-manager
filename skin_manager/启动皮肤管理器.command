#!/bin/zsh

manager_dir="${0:A:h}"
exec "$manager_dir/scripts/launch_web_gui.zsh" "$@"
