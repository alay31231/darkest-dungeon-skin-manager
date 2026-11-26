#!/bin/zsh

manager_dir="${0:A:h:h}"

# Finder does not inherit an activated Conda shell.  Prefer the active Conda
# interpreter, then Python 3.12 in common Conda locations, and finally any
# usable Python 3.9+ on PATH (including Apple's system Python).
python_candidates=()
if [[ -n "${SKIN_MANAGER_PYTHON:-}" ]]; then
  python_candidates+=("$SKIN_MANAGER_PYTHON")
fi
if [[ -n "${CONDA_PREFIX:-}" ]]; then
  python_candidates+=("$CONDA_PREFIX/bin/python3")
fi
for python_name in python3.12 python3; do
  python_path="$(whence -p "$python_name" 2>/dev/null)"
  if [[ -n "$python_path" ]]; then
    python_candidates+=("$python_path")
  fi
done
for framework_python in /Library/Frameworks/Python.framework/Versions/*/bin/python3(N); do
  python_candidates+=("$framework_python")
done
python_candidates+=(/opt/homebrew/bin/python3 /usr/local/bin/python3)
for conda_root in "$HOME/miniforge3" "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/mambaforge" "$HOME/opt/anaconda3" "/opt/anaconda3" "/opt/miniconda3" "/opt/miniforge3"; do
  python_candidates+=("$conda_root/bin/python3")
  for env_python in "$conda_root"/envs/*/bin/python3(N); do
    python_candidates+=("$env_python")
  done
done

chosen_python=""
fallback_python=""
for candidate in "${python_candidates[@]}"; do
  [[ -x "$candidate" ]] || continue
  version_line="$("$candidate" -c 'import sys; print(sys.version_info.major, sys.version_info.minor)' 2>/dev/null)"
  version_major="${version_line%% *}"
  version_minor="${version_line##* }"
  [[ "$version_major" == <-> && "$version_minor" == <-> ]] || continue
  (( version_major > 3 || (version_major == 3 && version_minor >= 9) )) || continue
  if (( version_major == 3 && version_minor == 12 )); then
    chosen_python="$candidate"
    break
  fi
  [[ -n "$fallback_python" ]] || fallback_python="$candidate"
done
[[ -n "$chosen_python" ]] || chosen_python="$fallback_python"

if [[ -z "$chosen_python" ]]; then
  /usr/bin/osascript -e 'display dialog "启动管理器需要 Python。请从 python.org 安装 macOS 版 Python 3.12，安装完成后重新打开管理器。" buttons {"好"} default button "好" with icon stop'
  exit 2
fi

cd "$manager_dir/.." || exit 1
export PYTHONDONTWRITEBYTECODE=1
exec "$chosen_python" -m skin_manager.web_gui "$@"
