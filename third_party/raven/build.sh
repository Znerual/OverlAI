#!/usr/bin/env bash
# Build the Raven GUI library OverlAI draws with, at a pinned commit plus our
# patches, and put the shared library and its Python binding in build/raven/.
#
# Raven is not on PyPI yet and its API still moves daily, so OverlAI pins one
# commit rather than following a branch. See third_party/raven/README.md.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
RAVEN_REPO=${RAVEN_REPO:-https://github.com/oscar-soirey/Raven.git}
RAVEN_COMMIT=$(tr -d '[:space:]' < "$HERE/COMMIT")
SRC=${RAVEN_SRC:-$REPO/build/raven-src}
OUT=${RAVEN_OUT:-$REPO/build/raven}

say() { printf '\033[1m==>\033[0m %s\n' "$1"; }

if [[ ! -d "$SRC/.git" ]]; then
  say "Cloning Raven into $SRC"
  mkdir -p "$(dirname "$SRC")"
  git clone --quiet "$RAVEN_REPO" "$SRC"
fi

# The patches are applied on top of the pin every time, on a throwaway branch,
# so a re-run after changing a patch or the pin gives the same tree as a fresh
# clone would.
git -C "$SRC" fetch --quiet origin
say "Raven ${RAVEN_COMMIT:0:12} + $(ls "$HERE"/patches/*.patch | wc -l) patch(es)"
git -C "$SRC" checkout --quiet --force -B overlai "$RAVEN_COMMIT"
for patch in "$HERE"/patches/*.patch; do
  git -C "$SRC" -c user.name=overlai -c user.email=overlai@localhost am --quiet "$patch"
done

say "Building libraven.so"
GENERATOR=()
command -v ninja >/dev/null && GENERATOR=(-G Ninja)
cmake -S "$SRC" -B "$SRC/build" "${GENERATOR[@]}" \
  -DCMAKE_BUILD_TYPE=Release -DRAVEN_BUILD_SHARED=ON >/dev/null
cmake --build "$SRC/build" --parallel --target raven >/dev/null

# Installed by rename, never by overwriting: a running Daemon has the old
# libraven.so mapped, and writing into that file under it is a segfault the
# next time it runs code from the changed pages.
mkdir -p "$OUT"
install_atomically() {  # source, target
  cp -P "$1" "$2.new" && mv -f "$2.new" "$2"
}
for lib in "$SRC"/build/libraven.so*; do
  install_atomically "$lib" "$OUT/$(basename "$lib")"
done
install_atomically "$SRC/bindings/python/raven.py" "$OUT/raven.py"
git -C "$SRC" rev-parse HEAD > "$OUT/BUILT_FROM"
say "Raven is in $OUT"
