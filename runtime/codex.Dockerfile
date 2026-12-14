ARG PROFILE_IMAGE=sandbox-harness-parallel-ali-profile:build
FROM ${PROFILE_IMAGE}
USER root
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG CODEX_VERSION=0.177.4
ARG CODEX_INTEGRITY=sha512-lfogbYX9uDPAxBbIsVx1RbkYqwmi3Ir8EtY5O/yc3C2/lw0wFT91gNxh52Pv3jAymVjG67t5xByWEms3IX7rpw==
RUN export npm_config_cache=/tmp/npm-cache && \
    test "$(npm view --registry "${NPM_REGISTRY}" "@openai/codex@${CODEX_VERSION}" dist.integrity)" = "${CODEX_INTEGRITY}" && \
    npm install --global --registry "${NPM_REGISTRY}" --no-audit --no-fund "@openai/codex@${CODEX_VERSION}" && \
    node -e "if(require('/usr/local/lib/node_modules/@openai/codex/package.json').version !== '${CODEX_VERSION}') process.exit(1)" && \
    codex --version | grep -Fx "codex-cli ${CODEX_VERSION}" && rm -rf /tmp/npm-cache
COPY runtime/harness_client_probe.py /opt/platform/harness_client_probe.py
RUN chmod 0444 /opt/platform/harness_client_probe.py
USER 10001:10001
