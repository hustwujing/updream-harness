ARG PROFILE_IMAGE=sandbox-harness-parallel-ali-profile:build
FROM ${PROFILE_IMAGE}
USER root
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG CLAUDE_CODE_VERSION=2.1.346
ARG CLAUDE_CODE_INTEGRITY=sha512-V43QT4ASZlnSE5Jo0gUkg/JDWcjUS2OhQNuNp5d2ULYUj+NuvWg5LRCc4jizUSTnt63Pci6E+4aZOMDSX5whVA==
RUN export npm_config_cache=/tmp/npm-cache && \
    test "$(npm view --registry "${NPM_REGISTRY}" "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" dist.integrity)" = "${CLAUDE_CODE_INTEGRITY}" && \
    npm install --global --registry "${NPM_REGISTRY}" --no-audit --no-fund "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" && \
    node -e "if(require('/usr/local/lib/node_modules/@anthropic-ai/claude-code/package.json').version !== '${CLAUDE_CODE_VERSION}') process.exit(1)" && \
    claude --version | grep -F "${CLAUDE_CODE_VERSION} (Claude Code)" && rm -rf /tmp/npm-cache
COPY runtime/harness_client_probe.py /opt/platform/harness_client_probe.py
RUN chmod 0444 /opt/platform/harness_client_probe.py
USER 10001:10001
