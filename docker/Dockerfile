# Netloom in a container: KiCad 10 (kicad-cli, pcbnew, ngspice), the Freerouting autorouter
# and the built web client.
# Build from the repository root:  docker compose -f docker/compose.yml up -d --build
# KiCad publishes its image for amd64 only, so on Apple Silicon it runs emulated.

FROM node:22-slim AS web
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY web/package.json web/package-lock.json web/
RUN npm --prefix web ci
COPY web/ web/
# the build writes a record of its sources, which the server compares at start
COPY scripts/netloom/web_build.py scripts/netloom/web_build.py
RUN npm --prefix web run build

FROM --platform=linux/amd64 kicad/kicad:10.0
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-pip socat poppler-utils librsvg2-bin git curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY requirements-dxf.txt requirements-mcp.txt requirements-pdf.txt /tmp/
RUN pip3 install --no-cache-dir --break-system-packages --ignore-installed \
    -r /tmp/requirements-dxf.txt -r /tmp/requirements-mcp.txt -r /tmp/requirements-pdf.txt
# The helper interpreter (NETLOOM_PYTHON) for the LCSC part import (easyeda2kicad), the
# SKiDL build and the file summary (kiutils). In a venv of its own, so its packages never
# meet the system python3 that KiCad's pcbnew belongs to.
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/eda \
 && /opt/eda/bin/pip install --no-cache-dir skidl kiutils easyeda2kicad \
 && /opt/eda/bin/python -c "import skidl, kiutils, easyeda2kicad" && test -x /opt/eda/bin/easyeda2kicad
# The autorouter (design.autoroute): Freerouting 2.5.0 as a JAR with its own Java 25 runtime,
# behind a freerouting-cli wrapper on the PATH. The JAR is checked against its checksum.
RUN mkdir -p /opt/freerouting/jre \
 && curl -fsSL -o /opt/freerouting/freerouting.jar \
      https://github.com/freerouting/freerouting/releases/download/v2.5.0/freerouting-2.5.0.jar \
 && echo "f6f51bb02245e8e717f9359bd260cc9c5c0b1bc0acc8b7cb2cd5b8ffeb5de3c7  /opt/freerouting/freerouting.jar" | sha256sum -c - \
 && curl -fsSL "https://api.adoptium.net/v3/binary/latest/25/ga/linux/x64/jre/hotspot/normal/eclipse" \
      | tar -xz -C /opt/freerouting/jre --strip-components=1 \
 && printf '#!/bin/sh\nexec /opt/freerouting/jre/bin/java -jar /opt/freerouting/freerouting.jar "$@"\n' > /usr/local/bin/freerouting-cli \
 && chmod +x /usr/local/bin/freerouting-cli && /opt/freerouting/jre/bin/java -version
COPY . /opt/netloom/
COPY --from=web /src/web/dist /opt/netloom/web/dist
COPY docker/entrypoint.sh /usr/local/bin/netloom-entrypoint
RUN chmod +x /usr/local/bin/netloom-entrypoint && mkdir -p /projects /home/kicad/.netloom /home/kicad/.claude \
 && chown -R kicad:kicad /projects /home/kicad/.netloom /home/kicad/.claude
USER kicad
# Claude Code, for the provider "Claude (your subscription, no key)". Its sign-in and
# settings live in CLAUDE_CONFIG_DIR, which the compose file keeps in a volume.
# KiCad's pcbnew module belongs to the system python3 of this image (the autorouter needs it).
ENV HOME=/home/kicad PYTHONUNBUFFERED=1 NETLOOM_ROOTS=/projects \
    NETLOOM_KICAD_PYTHON=/usr/bin/python3 NETLOOM_PYTHON=/opt/eda/bin/python \
    CLAUDE_CONFIG_DIR=/home/kicad/.claude PATH=/home/kicad/.local/bin:$PATH \
    DISABLE_AUTOUPDATER=1
RUN curl -fsSL https://claude.ai/install.sh | bash && claude --version
EXPOSE 8765
ENTRYPOINT ["netloom-entrypoint"]
