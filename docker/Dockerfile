# The sh-elf toolchain build.sh and patches/*/build.sh run in: binutils 2.34, gcc 9.3.0, newlib 4.1.0. No SGL.
#   docker build --platform linux/amd64 -t switchboard-build docker/   (then SB_BUILD_IMAGE=switchboard-build)   (an hour under emulation)

FROM --platform=linux/amd64 ubuntu:22.04

RUN apt-get update && apt-get install -y \
    build-essential texinfo bison flex wget \
    libgmp-dev libmpfr-dev libmpc-dev libisl-dev \
    zlib1g-dev libexpat1-dev make mkisofs \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

ENV BINUTILS_VER=2.34 GCC_VER=9.3.0 NEWLIB_VER=4.1.0 \
    TARGET=sh-elf PREFIX=/opt/saturn-sdk

WORKDIR /build
RUN wget -q https://ftp.gnu.org/gnu/binutils/binutils-${BINUTILS_VER}.tar.xz && \
    tar xf binutils-${BINUTILS_VER}.tar.xz && \
    mkdir binutils-build && cd binutils-build && \
    ../binutils-${BINUTILS_VER}/configure --target=${TARGET} --prefix=${PREFIX} \
        --disable-nls --disable-werror && \
    make -j$(nproc) && make install

RUN wget -q https://ftp.gnu.org/gnu/gcc/gcc-${GCC_VER}/gcc-${GCC_VER}.tar.xz && \
    tar xf gcc-${GCC_VER}.tar.xz && \
    mkdir gcc-build && cd gcc-build && \
    ../gcc-${GCC_VER}/configure --target=${TARGET} --prefix=${PREFIX} \
        --enable-languages=c --without-headers --with-newlib \
        --disable-shared --disable-threads --disable-libssp --disable-libgomp \
        --disable-nls --disable-werror && \
    make -j$(nproc) all-gcc all-target-libgcc && \
    make install-gcc install-target-libgcc

ENV PATH="${PREFIX}/bin:${PATH}"
RUN wget -q https://sourceware.org/pub/newlib/newlib-${NEWLIB_VER}.tar.gz && \
    tar xf newlib-${NEWLIB_VER}.tar.gz && \
    mkdir newlib-build && cd newlib-build && \
    ../newlib-${NEWLIB_VER}/configure --target=${TARGET} --prefix=${PREFIX} \
        --disable-newlib-supplied-syscalls --disable-nls && \
    make -j$(nproc) && make install

RUN rm -rf /build

ENV SATURN_SDK_ROOT=${PREFIX}
WORKDIR /workspace
