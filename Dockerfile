
FROM ubuntu:22.04

ARG WRF_VERSION=4.7.1
ARG WPS_VERSION=4.7.0
ARG BUILD_JOBS=4

ENV DEBIAN_FRONTEND=noninteractive TZ=UTC

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential gfortran csh tcsh m4 perl file curl git ca-certificates tzdata \
      libnetcdf-dev libnetcdff-dev netcdf-bin \
      libopenmpi-dev openmpi-bin \
      libjasper-dev libpng-dev zlib1g-dev \
      python3 python3-numpy python3-matplotlib python3-netcdf4 \
 && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /opt/netcdf \
 && ln -s /usr/include /opt/netcdf/include \
 && ln -s /usr/lib/x86_64-linux-gnu /opt/netcdf/lib

ENV NETCDF=/opt/netcdf \
    NETCDF_classic=1 \
    WRFIO_NCD_LARGE_FILE_SUPPORT=1 \
    WRF_EM_CORE=1 \
    WRF_NMM_CORE=0 \
    JASPERLIB=/usr/lib/x86_64-linux-gnu \
    JASPERINC=/usr/include

RUN set -eux; \
    mkdir /opt/WRF; \
    curl -fsSL "https://github.com/wrf-model/WRF/releases/download/v${WRF_VERSION}/v${WRF_VERSION}.tar.gz" \
      | tar -xz --strip-components=1 -C /opt/WRF; \
    cd /opt/WRF; \
    printf '34\n1\n' | ./configure > configure.log 2>&1 || { cat configure.log; exit 1; }; \
    grep -Eq '^DMPARALLEL[[:space:]]*=[[:space:]]*1' configure.wrf; \
    grep -Eq '^SFC[[:space:]]*=[[:space:]]*gfortran' configure.wrf; \
    (./compile -j "${BUILD_JOBS}" em_real > compile.log 2>&1 || ./compile em_real >> compile.log 2>&1) || true; \
    test -x main/wrf.exe -a -x main/real.exe || { tail -n 80 compile.log; exit 1; }; \
    git clone --depth 1 --branch "v${WPS_VERSION}" https://github.com/wrf-model/WPS.git /opt/WPS; \
    cd /opt/WPS; \
    printf '1\n' | ./configure > configure.log 2>&1 || { cat configure.log; exit 1; }; \
    ./compile > compile.log 2>&1 || true; \
    test -x geogrid.exe -a -x ungrib.exe -a -x metgrid.exe || { tail -n 80 compile.log; exit 1; }; \
    find /opt/WRF /opt/WPS \( -name '*.o' -o -name '*.a' -o -name '*.mod' \) -delete; \
    rm -rf /opt/WRF/test /opt/WRF/doc /opt/WPS/.git

ENV OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OMPI_MCA_btl_vader_single_copy_mechanism=none \
    OMPI_MCA_rmaps_base_oversubscribe=1 \
    OMP_NUM_THREADS=1

WORKDIR /work
