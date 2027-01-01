FROM node:24-bookworm-slim

ARG CODEX_VERSION=0.180.0
ARG CLAUDE_VERSION=2.1.358
ARG MICROMAMBA_VERSION=2.9.0-0
ARG TARGETARCH

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=America/Denver

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        bubblewrap \
        ca-certificates \
        curl \
        git \
        gh \
        jq \
        less \
        openssh-client \
        procps \
        python3 \
        ripgrep \
        tini \
        tzdata \
    && ln -snf "/usr/share/zoneinfo/${TZ}" /etc/localtime \
    && printf '%s\n' "$TZ" >/etc/timezone \
    && case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
        amd64) micromamba_arch=linux-64 ;; \
        arm64) micromamba_arch=linux-aarch64 ;; \
        *) echo "Unsupported architecture: ${TARGETARCH:-unknown}" >&2; exit 1 ;; \
    esac \
    && micromamba_asset="micromamba-${micromamba_arch}" \
    && micromamba_url="https://github.com/mamba-org/micromamba-releases/releases/download/${MICROMAMBA_VERSION}/${micromamba_asset}" \
    && curl -fsSL "${micromamba_url}" -o /tmp/micromamba \
    && curl -fsSL "${micromamba_url}.sha256" -o /tmp/micromamba.sha256 \
    && printf '%s  %s\n' "$(cat /tmp/micromamba.sha256)" /tmp/micromamba | sha256sum -c - \
    && install -m 0755 /tmp/micromamba /usr/local/bin/micromamba \
    && npm install --global "@openai/codex@${CODEX_VERSION}" \
    && npm install --global "@anthropic-ai/claude-code@${CLAUDE_VERSION}" \
    && claude --version \
    && npm cache clean --force \
    && rm -f /tmp/micromamba /tmp/micromamba.sha256 \
    && rm -rf /var/lib/apt/lists/*

COPY --chown=0:0 --chmod=0644 cx-env-profile.sh /etc/profile.d/cx-env.sh
COPY cx-entrypoint cx-env cx-remote cx-agent cx-codex-resume.mjs cx-codex-config.mjs cx-claude-config.mjs cx-claude-trust.mjs /usr/local/bin/
COPY --chown=0:0 --chmod=0755 cx-gh /usr/local/bin/gh
COPY --chown=0:0 --chmod=0755 cx-watch cx-workflow cx-call /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx_codex_open.py cx-watch-github.cjs cx-workflow-github.cjs cx-workflow-preset.cjs cx-limits.json cx-workflow-issue.cjs cx-workflow-board.cjs cx-workflow-facts.cjs /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-sessions.cjs cx-workflow-service.cjs cx-session-menu.mjs cx-sessions.mjs /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-parent.cjs cx-workflow-parent-rpc.cjs /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-native-spawn.cjs /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-native-claude.cjs /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-native-batch.cjs /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-parent-current.cjs cx-workflow-parent-peer.py /usr/local/bin/
COPY --chown=0:0 --chmod=0644 cx-workflow-claude-owner.cjs cx-workflow-claude-peer.py cx-workflow-parent-claude.cjs /usr/local/bin/
LABEL io.cx.accounts="1"
LABEL io.cx.ssh-agents="2"
LABEL io.cx.github-token-file="1"
# Create the skill directories first: COPY --chmod also applies its file mode to
# parent directories it creates, and 0644 directories are not searchable.
RUN install -d -o 0 -g 0 -m 0755 /opt/cx /opt/cx/skills /opt/cx/skills/cx-workflow
COPY cx-guidance.txt /opt/cx/guidance.txt
COPY --chown=0:0 --chmod=0644 skills/cx-workflow/SKILL.md /opt/cx/skills/cx-workflow/SKILL.md
COPY --chown=0:0 mcp/ /opt/cx-mcp/
RUN cd /opt/cx-mcp && npm ci --omit=dev --ignore-scripts && npm cache clean --force \
    && chmod -R a+rX,go-w /opt/cx-mcp

# The actual UID/GID is supplied by `docker run`.
RUN chmod 0755 /usr/local/bin/cx-entrypoint /usr/local/bin/cx-env /usr/local/bin/cx-remote /usr/local/bin/cx-agent \
    && chmod 0644 /usr/local/bin/cx-codex-config.mjs /usr/local/bin/cx-codex-resume.mjs /usr/local/bin/cx-claude-config.mjs /usr/local/bin/cx-claude-trust.mjs /opt/cx/guidance.txt \
    && mkdir -p /workspace/main /workspace/cx-external /workspace/remote /workspace/.claude /cx-env /codex-home /claude-home /cx-history /home/codex \
    && chmod 1777 /workspace /cx-env /codex-home /home/codex

ENV HOME=/home/codex
ENV CODEX_HOME=/codex-home
ENV CLAUDE_CONFIG_DIR=/claude-home
ENV DISABLE_AUTOUPDATER=1
ENV DISABLE_UPDATES=1
ENV MAMBA_ROOT_PREFIX=/cx-env
ENV PAGER=less
ENV LESS=-FRX
ENV TERM=xterm-256color
# At the end, because it changes with every version. See build_image in bin/cx.
ARG CX_ENGINE=""
ENV CX_ENGINE=$CX_ENGINE

WORKDIR /workspace

ENTRYPOINT ["/usr/local/bin/cx-entrypoint"]
