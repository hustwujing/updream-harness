"""Registered Aliyun adapter for the provider release publisher."""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _implementation():
    path=Path(__file__).resolve().parents[2]/"ali"/"publish-runtime-templates.py"
    spec=importlib.util.spec_from_file_location("aliyun_runtime_template_publisher",path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def publisher():return _implementation().publisher()
