# WRF + WPS for the forecast workflow: gfortran + OpenMPI (dmpar), Ubuntu 22.04.
FROM ubuntu:22.04

ARG WRF_VERSION=4.7.1
ARG WPS_VERSION=4.7.0
ARG BUILD_JOBS=4
# 1 = compile WRF with radar heating in the digital filter (experimental image).
ARG DFI_RADAR=0

ENV DEBIAN_FRONTEND=noninteractive TZ=UTC

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential gfortran csh tcsh m4 perl file curl git ca-certificates tzdata \
      libnetcdf-dev libnetcdff-dev netcdf-bin \
      libopenmpi-dev openmpi-bin \
      python3 python3-pip python3-numpy python3-matplotlib python3-netcdf4 software-properties-common \
 && rm -rf /var/lib/apt/lists/*

# RadarX 0.6 wheels target CPython 3.12. Obtain an isolated, portable
# Python 3.12 with uv instead of adding the Deadsnakes PPA (whose signing-key
# import is unreliable in container builds). Keep radar dependencies separate
# from Ubuntu's system Python used by WRF utilities.
RUN set -eux; \
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh; \
    export UV_PYTHON_INSTALL_DIR=/opt/uv-python; \
    uv python install 3.12; \
    uv venv --python 3.12 /opt/radar-venv; \
    uv pip install --python /opt/radar-venv/bin/python pip

# Ubuntu keeps netCDF in multiarch dirs; WRF/WPS expect $NETCDF/{include,lib}.
RUN mkdir -p /opt/netcdf \
 && ln -s /usr/include /opt/netcdf/include \
 && ln -s /usr/lib/x86_64-linux-gnu /opt/netcdf/lib

# NETCDF_classic=1 avoids linking against Debian's renamed libhdf5_serial.
ENV NETCDF=/opt/netcdf \
    NETCDF_classic=1 \
    WRFIO_NCD_LARGE_FILE_SUPPORT=1 \
    WRF_EM_CORE=1 \
    WRF_NMM_CORE=0

COPY scripts/patch_wrf.py /tmp/patch_wrf.py

# One RUN for WRF + WPS so the object files can be deleted in the same layer.
#   WRF configure: 34 = gfortran/gcc dmpar, then 1 = basic nesting
#   WPS configure: 1  = gfortran serial (with GRIB2); --build-grib2-libs compiles the
#                       zlib/libpng/JasPer sources bundled in WPS/external (Ubuntu 22.04
#                       has no libjasper-dev package)
RUN set -eux; \
    mkdir /opt/WRF; \
    curl -fsSL "https://github.com/wrf-model/WRF/releases/download/v${WRF_VERSION}/v${WRF_VERSION}.tar.gz" \
      | tar -xz --strip-components=1 -C /opt/WRF; \
    cd /opt/WRF; \
    python3 /tmp/patch_wrf.py /opt/WRF; \
    if [ "$DFI_RADAR" = 1 ]; then export WRF_DFI_RADAR=1; fi; \
    printf '34\n1\n' | ./configure > configure.log 2>&1 || { cat configure.log; exit 1; }; \
    grep -Eq '^DMPARALLEL[[:space:]]*=[[:space:]]*1' configure.wrf; \
    grep -Eq '^SFC[[:space:]]*=[[:space:]]*gfortran' configure.wrf; \
    sed -i -E '/^FCOPTIM[[:space:]]*=/ s/-O2/-O3 -march=x86-64-v3/' configure.wrf; \
    grep -Eq '^FCOPTIM[[:space:]]*=.*-march=x86-64-v3' configure.wrf; \
    ./compile em_real > compile.log 2>&1 || { tail -n 180 compile.log; exit 1; }; \
    test -x main/wrf.exe -a -x main/real.exe || { tail -n 80 compile.log; exit 1; }; \
    if [ "$DFI_RADAR" = 1 ]; then grep -q 'DWRF_DFI_RADAR=1' configure.wrf; touch /opt/WRF/RADAR_DFI; unset WRF_DFI_RADAR; fi; \
    git clone --depth 1 --branch "v${WPS_VERSION}" https://github.com/wrf-model/WPS.git /opt/WPS; \
    cd /opt/WPS; \
    printf '1\n' | ./configure --build-grib2-libs > configure.log 2>&1 || { cat configure.log; exit 1; }; \
    grep -q 'INTERNAL_GRIB2_PATH' configure.wps; \
    ./compile > compile.log 2>&1 || true; \
    test -x geogrid.exe -a -x ungrib.exe -a -x metgrid.exe || { tail -n 80 compile.log; exit 1; }; \
    find /opt/WRF /opt/WPS \( -name '*.o' -o -name '*.a' -o -name '*.mod' \) -delete; \
    rm -rf /opt/WRF/test /opt/WRF/doc /opt/WPS/.git

COPY requirements-radar.txt /tmp/requirements-radar.txt

# Build the matching WRFDA 4.7.1 radial-velocity assimilation executable.
# Keep it in a separate source tree so the operational WRF model build remains unchanged.
RUN set -eux; \
    git clone --depth 1 --branch "v${WRF_VERSION}" https://github.com/wrf-model/WRF.git /opt/WRFDA; \
    cd /opt/WRFDA; \
    export BUFR=1; \
    printf '34\n1\n' | ./configure wrfda > configure-wrfda.log 2>&1 || { cat configure-wrfda.log; exit 1; }; \
    grep -q 'DA_CORE=1' configure.wrf; \
    duplicate="var/da/da_minimisation/da_residual.inc"; \
    if [ -f "$duplicate" ]; then test ! -s "$duplicate" || { echo "Unexpected non-empty $duplicate"; exit 1; }; rm "$duplicate"; fi; \
    ./compile -j "${BUILD_JOBS}" all_wrfvar > compile-wrfda.log 2>&1 || { tail -n 100 compile-wrfda.log; exit 1; }; \
    test -x var/build/da_wrfvar.exe; \
    test -x var/obsproc/obsproc.exe; \
    test -s var/obsproc/obserr.txt; \
    test -s var/obsproc/msfc.tbl; \
    test -s /opt/WRF/var/run/be.dat.cv3; \
    /opt/radar-venv/bin/python -m pip install --upgrade pip; \
    /opt/radar-venv/bin/python -m pip install --no-cache-dir -r /tmp/requirements-radar.txt; \
    /opt/radar-venv/bin/python -c 'import radarx, xradar, xarray, netCDF4; print("Radar stack OK", xarray.__version__)'; \
    find /opt/WRFDA \( -name '*.o' -o -name '*.a' -o -name '*.mod' \) -delete; \
    rm -rf /opt/WRFDA/test /opt/WRFDA/doc /opt/WRFDA/.git

# mpirun as root inside a container; no ptrace for CMA; allow np > detected slots.
ENV OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OMPI_MCA_btl_vader_single_copy_mechanism=none \
    OMPI_MCA_rmaps_base_oversubscribe=1 \
    OMP_NUM_THREADS=1

WORKDIR /work
