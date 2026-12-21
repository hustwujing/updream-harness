from pathlib import Path
import json
import subprocess
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_foundation_installs_declared_browser_and_image_tools_from_domestic_mirrors():
    source = (ROOT / "runtime/foundation.Dockerfile").read_text()
    assert "ARG DEBIAN_MIRROR=https://mirrors.ustc.edu.cn" in source
    assert "ARG NPM_REGISTRY=https://registry.npmmirror.com" in source
    assert "ARG PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright" in source
    assert "imagemagick" in source
    assert "dvisvgm" in source and "texlive-latex-extra" in source
    assert "playwright install chromium" in source
    assert "PLAYWRIGHT_BROWSERS_PATH=/ms-playwright" in source


def test_runtime_user_is_named_and_keeps_stable_uid_contract():
    source=(ROOT/"runtime/base.Dockerfile").read_text()
    build=(ROOT/"runtime/build-images.sh").read_text()
    assert "ARG SANDBOX_USERNAME=updream" in source
    assert 'useradd --uid 10001 --gid 10001' in source
    assert 'SANDBOX_HARNESS_SANDBOX_USERNAME:-updream' in build


def test_runtime_workspace_remains_writable_when_provider_remaps_uid():
    required = ("/workspace", "/workspace/project", "/workspace/state",
        "/workspace/state/home", "/workspace/inbox", "/workspace/outputs", "/workspace/tmp")
    expected = "chmod 1777 " + " ".join(required)
    for dockerfile in ("runtime/bootstrap.Dockerfile", "runtime/base.Dockerfile"):
        source = (ROOT / dockerfile).read_text()
        assert expected in source


def test_runtime_python_dependencies_are_a_stable_layer_before_application_source():
    source = (ROOT / "runtime/base.Dockerfile").read_text()
    requirements = ROOT / "runtime/requirements-runtime.txt"
    assert requirements.is_file() and "opencv-python-headless==" in requirements.read_text()
    assert source.index("COPY runtime/requirements-runtime.txt") < source.index("COPY src")
    assert source.index("-r /tmp/requirements-runtime.txt") < source.index("COPY src")
    assert "COPY . /opt/platform" not in source
    assert "COPY src /opt/platform/src" not in source
    assert "ENTRYPOINT [\"python\", \"-m\", \"sandbox_bootstrap.main\"]" in source
    assert "bootstrap_entrypoint.sh /usr/local/bin/sandbox-harness-runtime" in source
    assert 'runtime_cli_dispatch.sh "/usr/local/bin/$command"' in source
    assert source.index("COPY src/sandbox_bootstrap") < source.index("ARG RELEASE=unknown")


def test_runtime_installs_supported_public_browser_helper():
    source = (ROOT / "runtime/base.Dockerfile").read_text()
    helper = ROOT / "runtime/browser_screenshot.mjs"
    assert "runtime/browser_screenshot.mjs /usr/local/bin/sandbox-browser-screenshot" in source
    helper_source=helper.read_text()
    assert "['localhost','127.0.0.1','::1']" in helper_source
    assert 'if (!localTarget) proxyBridge' in helper_source
    assert "runtime/chromium_proxy.cjs /usr/local/bin/chromium" in source
    assert "runtime/playwright_proxy_patch.cjs /usr/local/lib/sandbox-playwright-proxy.cjs" in source
    assert "runtime/proxy_bridge.cjs /usr/local/lib/sandbox-proxy-bridge.cjs" in source
    assert helper.is_file()
    text = helper.read_text()
    assert "rawArguments.length === 1" in text and "process.exit(0)" in text
    assert "proxy: proxyBridge.value" in text
    bridge = (ROOT / "runtime/proxy_bridge.cjs").read_text()
    assert "HTTPS_PROXY" in bridge
    assert "Proxy-Authorization: ${authorization}" in bridge
    assert "server.listen(0, '127.0.0.1'" in bridge
    assert "for (const socket of sockets) socket.destroy()" in bridge
    patch = (ROOT / "runtime/playwright_proxy_patch.cjs").read_text()
    assert "patchBrowserType(exported?.chromium)" in patch
    probe = (ROOT / "runtime/harness_client_probe.py").read_text()
    assert "executablePath:'/usr/local/bin/chromium'" in probe and "page.setContent" in probe


def test_chromium_wrapper_forwards_only_the_playwright_pipe(tmp_path):
    import shutil
    if not shutil.which("node"):
        pytest.skip("Node.js required for Chromium wrapper")
    # Supply the same two descriptors Playwright opens, and prove bidirectional
    # communication through the wrapper without starting an external browser.
    subprocess.run(["node", "-e", r"""
        const fs = require('node:fs'), {spawn} = require('node:child_process');
        const wrapper = process.argv[1], child = process.argv[2];
        fs.writeFileSync(child, '#!/usr/bin/env node\n' +
          "const fs=require('node:fs');const data=Buffer.alloc(4);" +
          "fs.readSync(3,data,0,4,null);fs.writeSync(4,data);", {mode:0o700});
        fs.writeFileSync(wrapper, fs.readFileSync('runtime/chromium_proxy.cjs','utf8')
          .replace('/usr/bin/chromium',child)
          .replace('/usr/local/lib/sandbox-proxy-bridge.cjs',require.resolve('./runtime/proxy_bridge.cjs')));
        const proc=spawn(process.execPath,[wrapper,'--remote-debugging-pipe'],{
          stdio:['ignore','ignore','inherit','pipe','pipe']});
        let output='';
        proc.stdio[4].on('data',data=>output+=data);
        proc.stdio[3].end('ping');
        proc.on('close',code=>{if(code!==0 || output!=='ping')process.exitCode=1});
    """,str(tmp_path/'wrapper.cjs'),str(tmp_path/'test-browser')],cwd=ROOT,check=True,timeout=15)


def test_runtime_installs_patch_helper_and_probes_recovered_dependencies():
    dockerfile = (ROOT / "runtime/base.Dockerfile").read_text()
    probe = (ROOT / "runtime/media_probe.py").read_text()
    dependencies = (ROOT / "pyproject.toml").read_text()
    assert "runtime/apply_patch.py /usr/local/bin/apply_patch" in dockerfile
    assert "runtime/manim_smoke.py /usr/local/bin/sandbox-manim-smoke" in dockerfile
    assert (ROOT / "runtime/apply_patch.py").is_file()
    assert '"beautifulsoup4>=4.12,<5"' in dependencies
    assert '"psutil>=6,<8"' in dependencies
    assert '"bs4"' in probe
    assert '"psutil"' in probe
    assert '"manim"' in probe and '"manimpango"' in probe


def test_parallel_runtime_uses_four_stable_layers_and_domestic_mirrors():
    bootstrap=(ROOT/"runtime/bootstrap.Dockerfile").read_text()
    common=(ROOT/"runtime/common.Dockerfile").read_text()
    assert "docker.m.daocloud.io/library/python" in bootstrap
    assert "ARG DEBIAN_MIRROR=https://mirrors.ustc.edu.cn" in bootstrap
    assert "USER 10001:10001" in bootstrap and 'ENTRYPOINT ["/usr/bin/tini"' in bootstrap
    assert "HEALTHCHECK" in bootstrap
    assert "runtime/requirements-runtime.txt /opt/bootstrap/requirements-runtime.txt" in bootstrap
    assert "skills" not in bootstrap.lower() and "ANTHROPIC_API_KEY" not in bootstrap
    assert "ARG NODE_MIRROR=https://npmmirror.com/mirrors/node" in common
    assert "ARG PYPI_INDEX=http://mirrors.cloud.aliyuncs.com/pypi/simple/" in common
    assert "/usr/local/lib/sandbox-proxy-bridge.cjs" in common
    assert "/usr/local/lib/sandbox-playwright-proxy.cjs" in common
    assert "COPY src/sandbox_runtime" not in common and "requirements-media" not in common


def test_parallel_common_layer_covers_bootstrap_and_dynamic_runtime_imports():
    requirements=(ROOT/"runtime/requirements-common.txt").read_text()
    for dependency in ("cryptography","fastapi","httpx","psutil","pydantic","uvicorn"):
        assert dependency+"==" in requirements
    bootstrap="\n".join(path.read_text() for path in (ROOT/"src/sandbox_bootstrap").glob("*.py"))
    runtime="\n".join(path.read_text() for path in (ROOT/"src/sandbox_runtime").glob("*.py"))
    assert "from cryptography" in bootstrap and "from cryptography" in runtime


def test_parallel_primary_restores_original_fonts_graphics_and_executable_probe():
    common=(ROOT/'runtime/common.Dockerfile').read_text()
    for package in ('fonts-liberation2','fonts-noto-color-emoji','fonts-wqy-zenhei',
            'libegl-mesa0','libegl1','libgles2','lmodern','mesa-utils','xauth'):
        assert package in common
    probe=ROOT/'runtime/original_compatibility_probe.py'
    assert probe.is_file()
    source=probe.read_text()
    for command in ('chromium','ffmpeg','libreoffice','manim','sandbox-transcribe'):
        assert repr(command) in source
    for module in ('faster_whisper','opencv-python-headless','rembg','trimesh'):
        assert module in source
    overlay=(ROOT/'runtime/asr-overlay.Dockerfile').read_text()
    build=(ROOT/'runtime/build-images.sh').read_text()
    assert 'ARG PROFILE_ID' in overlay
    assert 'sandbox-original-compatibility-probe' in overlay
    assert '--build-arg "PROFILE_ID=$profile"' in build


def test_parallel_profiles_are_dependency_only_and_cover_declared_catalog():
    catalog=json.loads((ROOT/"deploy/profile-catalog.example.json").read_text())
    expected={row["id"] for row in catalog["runtime_dependency_profiles"]}
    dockerfiles={path.stem for path in (ROOT/"runtime/profiles").glob("*.Dockerfile")}
    assert dockerfiles==expected=={"primary-full-cpu","general-cpu","media-cpu","office",
        "web-browser","data-analysis"}
    combined="\n".join((ROOT/"runtime/profiles"/f"{name}.Dockerfile").read_text()
        for name in sorted(expected))
    assert "COPY src/" not in combined and "OPENAI_API_KEY" not in combined
    assert "ANTHROPIC_API_KEY" not in combined and "runtime/skills" not in combined
    assert "ffmpeg" in (ROOT/"runtime/profiles/media-cpu.Dockerfile").read_text()
    assert "libreoffice" in (ROOT/"runtime/profiles/office.Dockerfile").read_text()
    assert "playwright install chromium" in (ROOT/"runtime/profiles/web-browser.Dockerfile").read_text()
    primary=(ROOT/"runtime/profiles/primary-full-cpu.Dockerfile").read_text()
    # This profile declares image-to-editable-ppt. A login shell discards the
    # Code Bundle's inherited PATH, so its already packaged CLI needs an image
    # entrypoint just like the other signed Runtime tools.
    assert '/usr/local/bin/editppt' in primary or 'sandbox-interact editppt' in primary
    web=(ROOT/"runtime/profiles/web-browser.Dockerfile").read_text()
    assert "npm install -g --force" in primary
    for value in ("sandbox-browser-screenshot","sandbox-browser-render","chromium_proxy.cjs"):
        assert value in primary and value in web
    assert "drawio_wrapper.sh" in primary and "xvfb" in primary
    drawio=(ROOT/"runtime/drawio_wrapper.sh").read_text()
    assert 'Xvfb "$display"' in drawio and "xvfb-run" not in drawio
    assert "trap cleanup EXIT INT TERM" in drawio
    assert "sqlglot" in (ROOT/"runtime/requirements-data.txt").read_text()
    assert all("sandbox-review" in (ROOT/"runtime/profiles"/f"{name}.Dockerfile").read_text()
        for name in expected)
    assert all("sandbox-file" in (ROOT/"runtime/profiles"/f"{name}.Dockerfile").read_text()
        for name in expected)


@pytest.mark.parametrize("harness,marker",[("codex","@openai/codex"),
    ("claude","@anthropic-ai/claude-code"),("deepseek","deepseek-harness-sdk")])
def test_parallel_harness_layer_is_thin(harness,marker):
    source=(ROOT/f"runtime/{harness}.Dockerfile").read_text()
    assert "ARG PROFILE_IMAGE=" in source and "FROM ${PROFILE_IMAGE}" in source
    assert marker in source
    assert "apt-get" not in source and "requirements-runtime" not in source
    assert "runtime/skills" not in source and "COPY src/" not in source


def test_selective_build_keeps_state_under_data2_and_reuses_original_vendor():
    source=(ROOT/"runtime/build-images.sh").read_text()
    assert 'python=${SANDBOX_HARNESS_BUILD_PYTHON:-$root/.venv/bin/python}' in source
    assert '"$python" "$root/runtime/skill_bundle.py" verify' in source
    assert 'output_root="$root/.data/image-build/$tag"' in source
    assert "/data2/wujing03/sandbox-harness-platform/runtime/vendor" in source
    assert 'cp --reflink=auto "$drawio_vendor/drawio-amd64-32.6.10.deb"' in source
    assert "partial development matrix" in source
    assert "BUILD_PROFILES" in source and "BUILD_HARNESSES" in source
    assert 'bootstrap_hash=$(content_hash bootstrap-v1' in source
    assert 'common_hash=$(content_hash "$bootstrap_hash"' in source
    assert 'profile_hash=$(content_hash "$common_hash"' in source
    assert 'SANDBOX_HARNESS_CODEX_SOURCE_IMAGE' not in source
    assert 'SANDBOX_HARNESS_CLAUDE_SOURCE_IMAGE' not in source
    assert 'harness_source' not in (ROOT/'runtime/codex.Dockerfile').read_text()
    assert 'harness_source' not in (ROOT/'runtime/claude.Dockerfile').read_text()
    assert 'harness_client_probe.py' in source
    assert '"$docker" run --rm --user 10001:10001 --entrypoint python' in source
    for value in ('codex_version=0.177.4','claude_version=2.1.346',
                  'deepseek_version=0.2.3a3'):
        assert value in source
    for value in ("requirements-runtime.txt","bundle_public_key.pem","bootstrap_entrypoint.sh",
            "runtime_cli_dispatch.sh","proxy_bridge.cjs","playwright_proxy_patch.cjs","apply_patch.py"):
        assert value in source


def test_harness_clients_are_latest_integrity_pinned_releases():
    codex=(ROOT/'runtime/codex.Dockerfile').read_text()
    claude=(ROOT/'runtime/claude.Dockerfile').read_text()
    deepseek=(ROOT/'runtime/deepseek.Dockerfile').read_text()
    assert 'CODEX_VERSION=0.177.4' in codex
    assert 'sha512-lfogbYX9uDPAxBbIsVx1RbkYqwmi3Ir8EtY5O/yc3C2/lw0wFT91gNxh52Pv3jAymVjG67t5xByWEms3IX7rpw==' in codex
    assert 'CLAUDE_CODE_VERSION=2.1.346' in claude
    assert 'sha512-V43QT4ASZlnSE5Jo0gUkg/JDWcjUS2OhQNuNp5d2ULYUj+NuvWg5LRCc4jizUSTnt63Pci6E+4aZOMDSX5whVA==' in claude
    assert 'DEEPSEEK_HARNESS_VERSION=0.2.3a3' in deepseek
    assert '34d519c2bfaabdb670b1b7d0a83a052ddcb2d1a22c79f7ef3372fe9e63b7aabb' in deepseek
    assert 'bc8c96614ea930489024f8fe2a4a7e0119940a5428bfafd00fc1bc7a3b373043' in deepseek
    assert 'npm view --registry' in codex and 'npm view --registry' in claude
    assert 'sha256sum -c -' in deepseek


def test_every_harness_image_probes_projectfs_fuse_dependencies():
    common=(ROOT/'runtime/common.Dockerfile').read_text()
    requirements=(ROOT/'runtime/requirements-common.txt').read_text()
    harness_probe=(ROOT/'runtime/harness_client_probe.py').read_text()
    assert 'fuse3 libfuse2' in common
    assert 'runtime/fuse_probe.py /usr/local/bin/sandbox-fuse-probe' in common
    assert 'fusepy==3.0.1' in requirements
    assert '["sandbox-fuse-probe","--import-only"]' in harness_probe


def test_profile_catalog_builder_requires_complete_digest_pinned_matrix(tmp_path):
    private=Ed25519PrivateKey.generate(); key=tmp_path/"key.pem"
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    template=json.loads((ROOT/"deploy/profile-catalog.example.json").read_text())
    rows=[]
    for profile in template["runtime_dependency_profiles"]:
        for harness in profile["supported_harnesses"]:
            digest=(profile["id"]+":"+harness).encode().hex()[:64].ljust(64,"0")
            rows.append(f"{profile['id']}\t{harness}\tregistry/{profile['id']}-{harness}@sha256:{digest}")
    matrix=tmp_path/"images.tsv";matrix.write_text("\n".join(rows)+"\n")
    output=tmp_path/"catalog.json"
    subprocess.run([sys.executable,str(ROOT/"runtime/build_profile_catalog.py"),
        "--matrix",str(matrix),"--template",str(ROOT/"deploy/profile-catalog.example.json"),
        "--output",str(output),"--signing-key",str(key),"--provider-overlay",
        str(ROOT/"deploy/ali/provider-releases.json")],check=True)
    built=json.loads(output.read_text())
    assert output.with_suffix(".json.sig").is_file()
    assert all(set(row["provider_releases"]["opensandbox"])==set(row["supported_harnesses"])
        for row in built["runtime_dependency_profiles"])
    assert all(set(row["provider_releases"]["aliyun"])==set(row["supported_harnesses"])
        for row in built["runtime_dependency_profiles"])
    matrix.write_text("\n".join(rows[:-1])+"\n")
    failure=subprocess.run([sys.executable,str(ROOT/"runtime/build_profile_catalog.py"),
        "--matrix",str(matrix),"--template",str(ROOT/"deploy/profile-catalog.example.json"),
        "--output",str(output),"--signing-key",str(key)],capture_output=True,text=True)
    assert failure.returncode!=0 and "incomplete" in failure.stderr
