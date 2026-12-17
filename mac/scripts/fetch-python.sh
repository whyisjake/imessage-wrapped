#!/bin/bash
# Download the pinned Python and unpack it to mac/build/python.
set -euo pipefail
cd "$(dirname "$0")/.."
source python.lock
mkdir -p build
archive="build/$FILE"
if [ ! -f "$archive" ]; then
  curl -fsSL --output "$archive.part" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/$RELEASE/${FILE/+/%2B}"
  mv "$archive.part" "$archive"
fi
if ! echo "$SHA256  $archive" | shasum -a 256 --check --status; then
  echo "❌ $FILE doesn't match the checksum in python.lock." >&2
  echo "   Delete mac/$archive and run this again." >&2
  exit 1
fi
rm -rf build/python
tar -xzf "$archive" -C build
