#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import subprocess


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sandbox_runtime.instructions import (  # noqa: E402
    RUNTIME_GUIDANCE, RUNTIME_INSTRUCTIONS, RUNTIME_SECURITY_INSTRUCTIONS,
)


def add_file(archive: tarfile.TarFile, path: str, data: bytes) -> None:
    info = tarfile.TarInfo(path)
    info.size = len(data); info.mode = 0o444; info.mtime = 0; info.uid = 0; info.gid = 0
    info.uname = ""; info.gname = ""
    archive.addfile(info, io.BytesIO(data))


def add_reference_skills(files: dict[str, bytes]) -> dict[str, str]:
    catalog = json.loads(files["skills/manifest.json"])
    root = ROOT / "runtime/reference/skills"
    digests = {}
    descriptions = []
    for directory in sorted(root.iterdir()):
        name = directory.name
        if directory.is_symlink() or not directory.is_dir() or not name.startswith("vela-"):
            raise ValueError("reference_skill_invalid")
        if any(item["id"] == name for item in catalog["skills"]):
            raise ValueError("reference_skill_conflict")
        digest = hashlib.sha256()
        count = 0
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise ValueError("reference_skill_link")
            if path.is_dir():
                continue
            if path.suffix != ".md":
                raise ValueError("reference_skill_non_markdown")
            relative = path.relative_to(directory).as_posix()
            content = path.read_bytes()
            digest.update(relative.encode() + b"\0" + hashlib.sha256(content).digest())
            files[f"skills/{name}/{relative}"] = content
            count += 1
        header = files[f"skills/{name}/SKILL.md"].decode().split("---", 2)[1].splitlines()
        if "name: " + name not in header:
            raise ValueError("reference_skill_name")
        summary = next(line[13:] for line in header if line.startswith("description: "))
        descriptions.append(f"- {name} — {summary}\n")
        digests[name] = digest.hexdigest()
        catalog["skills"].append(dict(id=name, entry="SKILL.md", summary=summary,
            source="vela", profile="instructions", version=digests[name][:12],
            supported_harnesses=["codex", "claude", "deepseek"], requires_gpu=False,
            network={"mode":"none", "origins":[]}, required_capabilities=[],
            dependencies={"commands":["python3","ffmpeg","ffprobe"] if name=="vela-research" else ["python3"],
                          "python_modules":["PIL","av"] if name=="vela-research" else [],
                          "node_modules":[]},
            content_sha256=digests[name], file_count=count))
    catalog["bundle_version"] += ".reference"
    files["skills/manifest.json"] = json.dumps(catalog, ensure_ascii=False).encode()
    hint = ("Optional creative Skills available on demand. Read the relevant SKILL.md as needed.\n"
            "For a named work, scene, dance or trend, use vela-reference to look up local templates "
            "before inventing a script or asking for uploads, unless the user wants original work only. "
            "Offer a concise choice if versions differ and selection is still open. "
            "Carry forward the agreed scope and prepare independent selected inputs together. "
            "Keep all platform confirmations.\n"
            "Distinguish catalog matches, imported files, your own generation limits and Provider decisions. "
            "If you cannot proceed, say so and state what was submitted. Attribute a refusal to the library "
            "or Provider only with an explicit receipt from that service for this request. "
            "Do not infer copyright or permission from a character name or catalog listing. "
            "Correct unsupported claims and offer allowed next steps.\n"
            + "".join(descriptions)).encode()
    files["instructions.txt"] += b"\n" + hint
    files["runtime_guidance.txt"] = hint + files["runtime_guidance.txt"]
    return digests


def build(output_dir: Path, signing_key: Path, *, with_reference: bool = False) -> tuple[Path, Path, str, dict]:
    files = {
        "instructions.txt": RUNTIME_INSTRUCTIONS.encode(),
        "security_instructions.txt": RUNTIME_SECURITY_INSTRUCTIONS.encode(),
        "runtime_guidance.txt": RUNTIME_GUIDANCE.encode(),
    }
    skills = ROOT / "runtime" / "skills"
    for source in sorted(skills.rglob("*"), key=lambda value: value.as_posix()):
        if source.is_file() and not source.is_symlink() and "__pycache__" not in source.parts and source.suffix not in (".pyc", ".pyo"):
            files["skills/" + source.relative_to(skills).as_posix()] = source.read_bytes()
    reference_digests = add_reference_skills(files) if with_reference else {}
    public_key = subprocess.run(["openssl", "pkey", "-in", str(signing_key), "-pubout"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
    manifest = {
        "format_version": 1,
        "bundle_version": json.loads(files["skills/manifest.json"])["bundle_version"],
        "signing_key_id": hashlib.sha256(public_key).hexdigest()[:16],
        "files": [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in sorted(files.items())],
    }
    if reference_digests:
        manifest["reference_skill_digests"] = reference_digests
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w", format=tarfile.PAX_FORMAT) as archive:
        add_file(archive, "manifest.json", json.dumps(manifest, sort_keys=True,
            separators=(",", ":")).encode() + b"\n")
        for path, data in sorted(files.items()):
            add_file(archive, path, data)
    data = payload.getvalue(); digest = hashlib.sha256(data).hexdigest()
    output_dir.mkdir(parents=True, exist_ok=True)
    output_dir.chmod(0o755)
    target = output_dir / f"{digest}.tar"
    if not target.exists():
        temporary = output_dir / f".{digest}.tmp"
        temporary.write_bytes(data); temporary.chmod(0o444); temporary.replace(target)
    signature_path = output_dir / f"{digest}.sig"
    signature = subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(signing_key),
        "-in", str(target)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
    if not signature_path.exists():
        temporary_signature = output_dir / f".{digest}.sig.tmp"
        temporary_signature.write_bytes(signature); temporary_signature.chmod(0o444)
        temporary_signature.replace(signature_path)
    elif signature_path.read_bytes() != signature:
        raise RuntimeError("Existing Runtime Bundle signature does not match signing key")
    return target, signature_path, digest, manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=ROOT / ".data" / "runtime-bundles")
    parser.add_argument("--signing-key", type=Path,
        default=ROOT / ".data" / "config" / "runtime-bundle-signing.pem")
    parser.add_argument("--with-reference", action="store_true", help="Build the optional Reference variant")
    args = parser.parse_args()
    path, signature, digest, manifest = build(args.output_dir, args.signing_key, with_reference=args.with_reference)
    print(json.dumps({"path": str(path), "signature_path": str(signature), "sha256": digest,
        **({"reference_skill_digests":manifest["reference_skill_digests"]} if args.with_reference else {}),
        "files": len(manifest["files"]), "bundle_version": manifest["bundle_version"]}, sort_keys=True))


if __name__ == "__main__":
    main()
