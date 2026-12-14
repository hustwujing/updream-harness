ARG PROFILE_IMAGE=sandbox-harness-parallel-ali-profile:build
FROM ${PROFILE_IMAGE}
USER root
ARG PYPI_INDEX=http://mirrors.cloud.aliyuncs.com/pypi/simple/
ARG DEEPSEEK_HARNESS_VERSION=0.2.3a3
ARG DEEPSEEK_HARNESS_SHA256=34d519c2bfaabdb670b1b7d0a83a052ddcb2d1a22c79f7ef3372fe9e63b7aabb
ARG DEEPSEEK_RUNTIME_SHA256=bc8c96614ea930489024f8fe2a4a7e0119940a5428bfafd00fc1bc7a3b373043
RUN mkdir -p /tmp/deepseek-harness && \
    pip download --no-deps --trusted-host mirrors.cloud.aliyuncs.com --index-url ${PYPI_INDEX} \
      --dest /tmp/deepseek-harness "deepseek-harness-sdk==${DEEPSEEK_HARNESS_VERSION}" \
      "deepseek-harness-runtime-bin==${DEEPSEEK_HARNESS_VERSION}" && \
    echo "${DEEPSEEK_HARNESS_SHA256}  /tmp/deepseek-harness/deepseek_harness_sdk-${DEEPSEEK_HARNESS_VERSION}-py3-none-any.whl" | sha256sum -c - && \
    echo "${DEEPSEEK_RUNTIME_SHA256}  /tmp/deepseek-harness/deepseek_harness_runtime_bin-${DEEPSEEK_HARNESS_VERSION}-py3-none-manylinux_2_28_x86_64.whl" | sha256sum -c - && \
    pip install --no-cache-dir --no-index /tmp/deepseek-harness/*.whl && \
    python -c "import importlib.metadata as m; assert m.version('deepseek-harness-sdk') == '${DEEPSEEK_HARNESS_VERSION}'; assert m.version('deepseek-harness-runtime-bin') == '${DEEPSEEK_HARNESS_VERSION}'" && \
    rm -rf /tmp/deepseek-harness
COPY runtime/harness_client_probe.py /opt/platform/harness_client_probe.py
RUN chmod 0444 /opt/platform/harness_client_probe.py
USER 10001:10001
