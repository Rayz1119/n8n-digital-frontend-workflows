FROM ubuntu:24.04 AS sta
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git build-essential cmake \
    tcl-dev swig bison flex libeigen3-dev zlib1g-dev autoconf automake libtool libfmt-dev libspdlog-dev libgtest-dev libgmock-dev
RUN git clone https://github.com/ivmai/cudd.git /cudd && cd /cudd \
    && git checkout f54f533303640afd5dbe47a05ebeabb3066f2a25 \
    && autoreconf -fi && ./configure --prefix=/usr/local && make -j4 && make install
RUN git clone https://github.com/The-OpenROAD-Project/OpenSTA.git /sta && cd /sta \
    && git checkout 80ffd6de1bec95ecd3b2db9fecfd841543eb8b07 \
    && cmake -B build -DCUDD_DIR=/usr/local -DCMAKE_BUILD_TYPE=Release \
    && cmake --build build -j4 --target sta && cp build/sta /usr/local/bin/sta

FROM node:24-bookworm-slim AS node

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3 make g++ git \
    verilator iverilog yosys tcl8.6 libtcl8.6 zlib1g \
    && rm -rf /var/lib/apt/lists/*
COPY --from=sta /usr/local/bin/sta /usr/local/bin/sta
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && npm install -g n8n@2.49.9 \
    && mkdir -p /home/ubuntu/.n8n /work && chown -R ubuntu:ubuntu /home/ubuntu /work
USER ubuntu
EXPOSE 5678
CMD ["n8n", "start"]
