#!/usr/bin/env bash
# Build GSI and the libraries it needs (gfortran + OpenMPI).
# Usage: build_gsi.sh [SOURCE_DIR] [PREFIX]
set -euo pipefail
SRC=${1:-/tmp/gsi-src}; PREFIX=${2:-/opt/gsi}; JOBS=${JOBS:-$(nproc)}
GSI_COMMIT=${GSI_COMMIT:-5cedbce3400d2ae9143f4ccecf27c17055854640}
mkdir -p "$SRC" "$PREFIX"; cd "$SRC"

build() {  # build NAME URL REF [cmake options...]
  local name=$1 url=$2 ref=$3; shift 3
  [[ -f $PREFIX/.done-$name ]] && return 0
  echo "== $name $ref"
  [[ -d $name ]] || git clone -q --depth 1 --branch "$ref" "$url" "$name"
  # CRTM 2.4 replaces CMAKE_Fortran_FLAGS, so patch the flag into its source.
  [[ $name != crtm ]] || sed -i 's/-g -fbacktrace -fconvert=big-endian/& -ffree-line-length-none/' crtm/libsrc/CMakeLists.txt
  { cmake -S "$name" -B "$name/build" -DCMAKE_INSTALL_PREFIX="$PREFIX" \
      -DCMAKE_PREFIX_PATH="$PREFIX" -DCMAKE_BUILD_TYPE=Release \
      -DBUILD_TESTING=OFF "$@" \
    && cmake --build "$name/build" -j "$JOBS" \
    && cmake --install "$name/build"; } > "$name.log" 2>&1 || { tail -n 40 "$name.log"; return 1; }
  touch "$PREFIX/.done-$name"
}
nc=https://github.com/NOAA-EMC
build bacio  $nc/NCEPLIBS-bacio  v2.4.1
build sigio  $nc/NCEPLIBS-sigio  v2.3.3
build sfcio  $nc/NCEPLIBS-sfcio  v1.4.2
build ncio   $nc/NCEPLIBS-ncio   v1.1.2
build bufr   $nc/NCEPLIBS-bufr   v12.1.0 -DENABLE_PYTHON=OFF
build w3emc  $nc/NCEPLIBS-w3emc  v2.10.0
build nemsio $nc/NCEPLIBS-nemsio v2.5.4
build ip     $nc/NCEPLIBS-ip     v5.1.0 -DBUILD_4=OFF
build wrf_io $nc/NCEPLIBS-wrf_io v1.2.0
build ncdiag $nc/GSI-ncdiag      v1.1.2
build crtm   https://github.com/JCSDA/crtm v2.4.0_emc.3

if [[ ! -d GSI ]]; then git clone -q --filter=blob:none $nc/GSI.git; git -C GSI checkout -q "$GSI_COMMIT"; fi
echo "== GSI"
{ cmake -S GSI -B GSI/build -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCMAKE_PREFIX_PATH="$PREFIX" \
    -DCMAKE_BUILD_TYPE=Release -DENABLE_MKL=OFF -DOPENMP=ON -DBUILD_ENKF=OFF -DBUILD_MGBF=ON \
  && cmake --build GSI/build -j "$JOBS" && cmake --install GSI/build; } > gsi.log 2>&1 \
  || { grep -m5 -B5 -E 'Error|error:' gsi.log; tail -n 30 gsi.log; exit 1; }
ls -l "$PREFIX"/bin
