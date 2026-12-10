#!/usr/bin/env sh
# Optional: download the backend's wheels on the host into
# backend/wheels/<amd64|arm64>/ so the Docker build can install them without
# PyPI (useful when pip inside Docker is slow). Pass the target arch, or it
# defaults to this machine's. Delete backend/wheels/ to go back to PyPI.
#   ./fetch_wheels.sh            # this machine
#   ./fetch_wheels.sh arm64      # for the Oracle Ampere VM
set -eu
cd "$(dirname "$0")"
target="${1:-}"
if [ -z "$target" ]; then
    case "$(uname -m)" in aarch64|arm64) target=arm64 ;; *) target=amd64 ;; esac
fi
case "$target" in arm64) arch=aarch64 ;; amd64) arch=x86_64 ;; *) echo "arch must be amd64 or arm64" >&2; exit 1 ;; esac
mkdir -p "wheels/$target"
python3 -m pip download -r requirements.txt -d "wheels/$target" \
    --only-binary=:all: --implementation cp --python-version 3.12 \
    --platform "manylinux_2_34_$arch" --platform "manylinux_2_28_$arch" \
    --platform "manylinux2014_$arch" --platform "manylinux_2_17_$arch"
echo "Wheels in backend/wheels/$target/"
