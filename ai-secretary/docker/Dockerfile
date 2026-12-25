# AI Secretary image = official Hermes Agent image (pinned tag) + secretary tools and profile.
#
# Step 1 (once per Hermes version) — build the official image from its release tag:
#   docker build -t hermes-agent:v2026.9.24 https://github.com/NousResearch/hermes-agent.git#v2026.9.24
# Step 2 — build this image (docker compose does it):
#   docker compose build
#
# The official image runs s6-overlay as PID 1, executes /etc/cont-init.d/* as root on start,
# then supervises the gateway as the unprivileged `hermes` user. HERMES_HOME is /opt/data.
ARG HERMES_IMAGE=hermes-agent:v2026.9.24
FROM ${HERMES_IMAGE}

USER root
ENV SECRETARY_CONFIG=/data/local/client.yaml \
    AUDIO_DIR=/data/local/audio \
    HERMES_TIMEZONE=Europe/Moscow

# Tools in their own virtualenv, so Hermes' sealed venv is untouched.
COPY tools /opt/secretary/tools
RUN /opt/hermes/.venv/bin/python -m venv /opt/secretary/venv \
    && /opt/secretary/venv/bin/python -m pip install --no-cache-dir --upgrade pip \
    && /opt/secretary/venv/bin/python -m pip install --no-cache-dir /opt/secretary/tools \
    && for b in secretary-tasks-mcp secretary-reports-mcp secretary-creative-mcp secretary-competitors-mcp secretary-legal-mcp secretary-cards-mcp secretary-glossary-fix secretary-ops; do \
         ln -sf /opt/secretary/venv/bin/$b /usr/local/bin/$b; done

# Profile files (persona, config, skills, schedules), examples, scripts, STT wrapper
COPY SOUL.md config.yaml distribution.yaml /opt/secretary/profile/
COPY skills /opt/secretary/profile/skills
COPY config /opt/secretary/config
COPY scripts /opt/secretary/scripts
COPY tools/src/secretary_tools/stt/transcribe.sh /opt/secretary/transcribe.sh
COPY --chmod=0755 docker/cont-init.d/03-secretary /etc/cont-init.d/03-secretary
RUN chmod 0755 /opt/secretary/transcribe.sh /opt/secretary/scripts/*.sh \
    && (command -v ffmpeg >/dev/null || (apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*))

# keep the base image's ENTRYPOINT (/init ...); default command = Telegram gateway
CMD ["gateway", "run"]
