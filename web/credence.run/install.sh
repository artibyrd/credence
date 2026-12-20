#!/usr/bin/env sh
# Credence Canonical One-Line Installer
# curl -fsSL https://credence.run/install.sh | sh
set -e

echo "=== Installing Credence CLI ==="

# Verify git is available (required for installing from GitHub source)
if ! command -v git >/dev/null 2>&1; then
  echo "Error: git is required to install Credence from source (https://git-scm.com)." >&2
  exit 1
fi

# Prefer uv tool if available (manages Python 3.12+ automatically)
if command -v uv >/dev/null 2>&1; then
  echo "Installing via uv tool..."
  uv tool install --upgrade git+https://github.com/artibyrd/credence
else
  # Verify Python 3.12+ for pipx / pip fallbacks
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: uv or python3 (3.12+) is required. Install uv (https://docs.astral.sh/uv/) or Python 3.12+ (https://python.org)." >&2
    exit 1
  fi

  PY_VERSION=$(python3 --version 2>&1 | sed -n 's/^Python \([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1.\2/p')
  PY_MAJOR=$(printf '%s' "$PY_VERSION" | cut -d. -f1)
  PY_MINOR=$(printf '%s' "$PY_VERSION" | cut -d. -f2)

  if [ -z "$PY_MAJOR" ] || [ -z "$PY_MINOR" ] || [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 12 ]; }; then
    echo "Error: Python 3.12+ is required. Found: Python ${PY_VERSION:-unknown}" >&2
    exit 1
  fi

  if command -v pipx >/dev/null 2>&1; then
    echo "Installing via pipx..."
    if pipx list 2>/dev/null | grep -q "package credence "; then
      pipx upgrade credence || pipx install --force git+https://github.com/artibyrd/credence
    else
      pipx install git+https://github.com/artibyrd/credence || pipx upgrade credence
    fi
  elif python3 -m pip --version >/dev/null 2>&1; then
    echo "Installing via pip --user..."
    python3 -m pip install --user --upgrade git+https://github.com/artibyrd/credence
  else
    echo "Error: Neither uv, pipx, nor pip found. Please install uv (https://docs.astral.sh/uv/), pipx, or pip." >&2
    exit 1
  fi
fi

echo ""
echo "=== Credence successfully installed! ==="
echo "Run 'credence --help' or 'credence identity show' to get started."
