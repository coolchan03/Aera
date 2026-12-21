#!/usr/bin/env bash
# Build the pinned GnuCash 5.17 library and Python bindings under MSYS2 UCRT64 on a
# Windows runner, then stage a self-contained engine directory (interpreter, bindings,
# GnuCash DLLs and data, plus the DLL dependency closure).
#
# Runs inside MSYS2 bash:  C:/msys64/usr/bin/bash.exe --noprofile --norc scripts/windows-gnucash-build.sh \
#   <source> <build> <engine> <logs>
# Inputs (positional arguments, or the matching environment variables):
#   GNC_SOURCE  path to the pinned third_party/gnucash checkout (Windows-style path)
#   GNC_BUILD   empty build directory
#   GNC_ENGINE  output engine directory (also the CMake install prefix)
#   GNC_LOGS    directory for one log per stage and stages.tsv
#   MSYS_ROOT   MSYS2 root (default C:/msys64)
#   GNC_JOBS    parallel build jobs (default: nproc)
set -uo pipefail

MSYS="${MSYS_ROOT:-C:/msys64}"
MSYS="${MSYS//\\//}"
export PATH="/ucrt64/bin:/usr/bin:/bin"
export MSYSTEM=UCRT64
export CHERE_INVOKING=1
export PYTHONDONTWRITEBYTECODE=1
export PYTHONNOUSERSITE=1
export PYTHONUTF8=1
export GSETTINGS_BACKEND=memory
export GUILE_AUTO_COMPILE=0

fixpath() { local p="${1//\\//}"; printf '%s' "$p"; }
SOURCE="$(fixpath "${1:-${GNC_SOURCE:-}}")"
BUILD="$(fixpath "${2:-${GNC_BUILD:-}}")"
ENGINE="$(fixpath "${3:-${GNC_ENGINE:-}}")"
LOGS="$(fixpath "${4:-${GNC_LOGS:-}}")"
JOBS="${GNC_JOBS:-$(nproc)}"
for name in SOURCE BUILD ENGINE LOGS; do
    if [ -z "${!name}" ]; then
        echo "$name is required (argument or GNC_* variable)" >&2
        exit 2
    fi
done
REPO_URL="https://github.com/Gnucash/gnucash-windows-deps-repo/releases/download/gnc-ucrt64-repo/"
PYTHON="$MSYS/ucrt64/bin/python.exe"

mkdir -p "$LOGS"
STAGES="$LOGS/stages.tsv"
: > "$STAGES"

run_stage() {
    local label="$1"
    shift
    local start=$SECONDS
    echo "=== STAGE $label"
    local code=0
    ( set -euo pipefail; "$@" ) >"$LOGS/$label.log" 2>&1 || code=$?
    local duration=$((SECONDS - start))
    printf '%s\t%s\t%s\n' "$label" "$code" "$duration" >> "$STAGES"
    if [ "$code" -ne 0 ]; then
        echo "=== STAGE FAILED $label exit=$code"
        tail -n 40 "$LOGS/$label.log"
        exit "$code"
    fi
    echo "=== STAGE PASSED $label (${duration}s)"
}

do_packages() {
    if [ ! -f /etc/pacman.d/gnupg/trustdb.gpg ]; then
        pacman-key --init
        pacman-key --populate msys2
    fi
    # A core upgrade can stop after replacing the runtime; finish it in a second pass.
    pacman -Syu --noconfirm || true
    pacman -Su --noconfirm
    if ! grep -q '^\[gnc-ucrt64\]' /etc/pacman.conf; then
        printf '\n[gnc-ucrt64]\nSigLevel = Optional TrustAll\nServer = %s\n' "$REPO_URL" >> /etc/pacman.conf
    fi
    pacman -Sy --noconfirm
    pacman -S --needed --noconfirm \
        mingw-w64-ucrt-x86_64-gcc \
        mingw-w64-ucrt-x86_64-cmake \
        mingw-w64-ucrt-x86_64-ninja \
        mingw-w64-ucrt-x86_64-pkgconf \
        mingw-w64-ucrt-x86_64-boost \
        mingw-w64-ucrt-x86_64-gettext-tools \
        mingw-w64-ucrt-x86_64-gtest \
        mingw-w64-ucrt-x86_64-libxml2 \
        mingw-w64-ucrt-x86_64-libxslt \
        mingw-w64-ucrt-x86_64-glib2 \
        mingw-w64-ucrt-x86_64-icu \
        mingw-w64-ucrt-x86_64-python \
        mingw-w64-ucrt-x86_64-zlib \
        mingw-w64-ucrt-x86_64-sqlite3 \
        mingw-w64-ucrt-x86_64-guile3 \
        mingw-w64-ucrt-x86_64-libdbi-drivers \
        'mingw-w64-ucrt-x86_64-swig=4.4.1-1' \
        msys/perl \
        msys/git
    pacman -Q > "$LOGS/package-inventory.log"
    test -x /ucrt64/bin/cmake.exe
    test -x /ucrt64/bin/gcc.exe
    test -x /ucrt64/bin/python.exe
    test -x /ucrt64/bin/swig.exe
    /ucrt64/bin/swig.exe -version
}

do_configure() {
    rm -rf "$BUILD"
    mkdir -p "$BUILD"
    export CC="$MSYS/ucrt64/bin/gcc.exe"
    export CXX="$MSYS/ucrt64/bin/g++.exe"
    export GNC_SHELL="$MSYS/usr/bin/bash.exe"
    # Required by GnuCash's CMake on Windows (borrowed/guile-json and scheme targets).
    export GUILE_LOAD_PATH="$MSYS/ucrt64/share/guile/3.0"
    export GUILE_LOAD_COMPILED_PATH="$MSYS/ucrt64/lib/guile/3.0/ccache"
    # GCC 16 reports additional static analysis warnings in the pinned 5.17 source;
    # upstream compiles with -Werror, so keep those specific warnings non-fatal.
    local warnings="-Wno-error=array-bounds -Wno-error=stringop-overflow -Wno-error=stringop-truncation -Wno-error=dangling-reference -Wno-error=maybe-uninitialized -Wno-error=format-truncation -Wno-error=deprecated-declarations -Wno-error=use-after-free -Wno-error=restrict -Wno-error=nonnull -Wno-error=address -Wno-error=tautological-compare -Wno-error=unused-variable -Wno-error=unused-but-set-variable -Wno-error=sign-compare -Wno-error=cast-function-type"
    cmake -S "$SOURCE" -B "$BUILD" -G Ninja \
        -DCMAKE_BUILD_TYPE=RelWithDebInfo \
        -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ \
        -DCMAKE_C_FLAGS="$warnings" -DCMAKE_CXX_FLAGS="$warnings" \
        -DWITH_GNUCASH=OFF -DWITH_PYTHON=ON -DWITH_SQL=ON \
        -DWITH_AQBANKING=OFF -DWITH_OFX=OFF -DMINGW64=ON \
        -DPython3_FIND_STRATEGY=LOCATION -DPython3_FIND_REGISTRY=NEVER \
        -DPython3_EXECUTABLE="$PYTHON" \
        -DPOD2MAN_EXECUTABLE="$MSYS/usr/bin/core_perl/pod2man" \
        -DCMAKE_PREFIX_PATH="$MSYS/ucrt64" -DBOOST_ROOT="$MSYS/ucrt64" \
        -DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF -DCMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY=OFF \
        -DCMAKE_INSTALL_PREFIX="$ENGINE"
}

do_build() {
    cmake --build "$BUILD" --parallel "$JOBS"
}

do_install() {
    rm -rf "$ENGINE"
    mkdir -p "$ENGINE"
    cmake --install "$BUILD"
}

do_stage_runtime() {
    local pyver site
    pyver="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    echo "python=$pyver"
    site="$ENGINE/lib/python$pyver/site-packages"
    mkdir -p "$ENGINE/bin" "$ENGINE/lib/python$pyver"
    # MinGW CMake names MODULE targets .dll; Python on Windows imports .pyd.
    # Copy each built binding module under the Python extension suffix.
    local mod found base
    for mod in _gnucash_core_c _sw_core_utils _sw_app_utils; do
        found="$(find "$BUILD" \( -name "${mod}.pyd" -o -name "${mod}.dll" -o -name "${mod}.*.pyd" \) | head -1)"
        [ -n "$found" ] || continue
        base="$(basename "$found")"
        case "$base" in
            *.pyd) cp -f "$found" "$site/gnucash/$base" ;;
            *.dll) cp -f "$found" "$site/gnucash/${base%.dll}.pyd" ;;
        esac
    done
    # Interpreter and standard library from the same UCRT64 Python.
    cp -f "$MSYS/ucrt64/bin/python.exe" "$ENGINE/bin/"
    cp -f "$MSYS/ucrt64/bin/python3.exe" "$ENGINE/bin/" 2>/dev/null || true
    cp -f "$MSYS/ucrt64/bin/python$pyver.exe" "$ENGINE/bin/" 2>/dev/null || true
    cp -f "$MSYS/ucrt64/bin/libpython$pyver.dll" "$ENGINE/bin/" 2>/dev/null || true
    cp -f "$MSYS/ucrt64/bin/libpython3.dll" "$ENGINE/bin/" 2>/dev/null || true
    cp -a "$MSYS/ucrt64/lib/python$pyver/." "$ENGINE/lib/python$pyver/"
    find "$ENGINE/lib/python$pyver" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
    # Guile scheme and compiled files, rebased under GNC_HOME at runtime.
    mkdir -p "$ENGINE/share/guile" "$ENGINE/lib/guile"
    cp -a "$MSYS/ucrt64/share/guile/." "$ENGINE/share/guile/"
    cp -a "$MSYS/ucrt64/lib/guile/." "$ENGINE/lib/guile/"
    # DLL dependency closure: start from everything installed and the Python modules
    # the worker loads, then copy referenced UCRT64/MSYS DLLs that are not present.
    local -A have=()
    local f key
    for f in "$ENGINE/bin"/*.dll "$ENGINE/bin"/*.exe; do
        [ -e "$f" ] || continue
        key="$(basename "$f" | tr 'A-Z' 'a-z')"
        have["$key"]=1
    done
    local pass added files line dep base
    for pass in 1 2 3 4; do
        added=0
        files="$(find "$ENGINE/bin" -maxdepth 1 \( -name '*.exe' -o -name '*.dll' \) -print; \
                 find "$site" -name '*.pyd' -print; \
                 find "$ENGINE/lib/python$pyver/lib-dynload" -name '*.pyd' -print 2>/dev/null)"
        while IFS= read -r line; do
            dep="$(printf '%s\n' "$line" | sed -n 's/.*=> \(\/[^ ]*\).*/\1/p')"
            case "$dep" in
                /ucrt64/bin/*|/usr/bin/*) ;;
                *) continue ;;
            esac
            [ -f "$dep" ] || continue
            base="$(basename "$dep")"
            key="$(printf '%s' "$base" | tr 'A-Z' 'a-z')"
            if [ -z "${have[$key]+x}" ]; then
                cp -f "$dep" "$ENGINE/bin/"
                have["$key"]=1
                added=$((added + 1))
                echo "copied dependency $base from $dep"
            fi
        done < <(for f in $files; do ldd "$f" 2>/dev/null; done)
        echo "dependency pass $pass added $added"
        [ "$added" -eq 0 ] && break
    done
    test -f "$site/gnucash/__init__.py"
    ls -l "$site/gnucash" | head -20
    ls -l "$ENGINE/bin" | wc -l
}

do_import_probe() {
    local pyver site
    pyver="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    site="$ENGINE/lib/python$pyver/site-packages"
    mkdir -p "$BUILD/probe/data" "$BUILD/probe/config" "$BUILD/probe/cache"
    export PYTHONPATH="$site"
    export GNC_UNINSTALLED=1
    export GNC_BUILDDIR="$ENGINE"
    export GNC_DATA_HOME="$BUILD/probe/data"
    export GNC_CONFIG_HOME="$BUILD/probe/config"
    export XDG_DATA_HOME="$BUILD/probe/data"
    export XDG_CONFIG_HOME="$BUILD/probe/config"
    export XDG_CACHE_HOME="$BUILD/probe/cache"
    export GNC_PROBE_BOOK="$BUILD/probe/probe-book.gnucash"
    "$ENGINE/bin/python.exe" -B - <<'PY'
import importlib
import os
from pathlib import Path
import sys

engine = Path(sys.executable).resolve().parents[1]
handles = []
if hasattr(os, "add_dll_directory"):
    handles.append(os.add_dll_directory(str(engine / "bin")))
import gnucash
from gnucash import Session, SessionOpenMode, Account, Transaction, Split, GncNumeric
from gnucash import _sw_core_utils
native = importlib.import_module("gnucash._gnucash_core_c")
version = _sw_core_utils.gnc_version()
print("gnucash", gnucash.__file__)
print("native", native.__file__)
print("version", version)
print("revision", _sw_core_utils.gnc_vcs_rev())
print("build_id", _sw_core_utils.gnc_build_id())
print("numeric", GncNumeric(12345, 100))
assert version == "5.17", version
assert Path(gnucash.__file__).resolve().is_relative_to((engine / "lib").resolve()), gnucash.__file__
assert Path(native.__file__).resolve().is_relative_to((engine / "lib").resolve()), native.__file__

book = Path(os.environ["GNC_PROBE_BOOK"])
if book.exists():
    book.unlink()
uri = "xml:///" + book.as_posix().lstrip("/")
session = Session(uri, SessionOpenMode.SESSION_NEW_STORE)
root = session.book.get_root_account()
assert root is not None
session.save()
session.end()
assert book.is_file() and book.stat().st_size > 0
reopened = Session(uri, SessionOpenMode.SESSION_NORMAL_OPEN)
assert reopened.book.get_root_account() is not None
reopened.end()
print("ENGINE_IMPORT_AND_BOOK_ROUNDTRIP_OK", book.stat().st_size)
PY
}

echo "source=$SOURCE build=$BUILD engine=$ENGINE logs=$LOGS jobs=$JOBS"
run_stage 01-packages do_packages
run_stage 02-configure do_configure
run_stage 03-build do_build
run_stage 04-install do_install
run_stage 05-stage-runtime do_stage_runtime
run_stage 06-import-probe do_import_probe
echo "WINDOWS_ENGINE_BUILD_OK"
