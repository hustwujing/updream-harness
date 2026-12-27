"""Generate the web projection from the CLI error registry."""
import json
from pathlib import Path

from sandbox_harness.common.contracts.tool_registry import browser_registry

if __name__ == "__main__":
    destination=Path(__file__).resolve().parents[1]/"web/src/tool-contracts.json"
    destination.write_text(json.dumps(browser_registry(),ensure_ascii=False,indent=2,sort_keys=True)+"\n")
