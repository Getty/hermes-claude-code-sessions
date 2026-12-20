"""The skill description against the limit of the pinned Hermes (card k49).

Hermes cuts a skill's description in the system-prompt skill index at `get_skill_desc_limit()`
(agent/skill_utils.py, default SKILL_PROMPT_DESC_LIMIT = 60 at the pin, raised only by a
profile's skills.index_desc_limit). A subprocess in the pinned venv, with a throwaway
HERMES_HOME, reads the limit and asks Hermes' own `extract_skill_description` what the index
shows; the test fails when that is not the whole description. The limit is read from the pin,
not hard-coded here. The maintainer's own Hermes home is never touched.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from fakes import hermes_cwd, hermes_missing_reason, hermes_python
from ruamel.yaml import YAML

REPO = Path(__file__).resolve().parents[2]
DEV = REPO / ".dev"
VENV_PYTHON = hermes_python()
SKILL_MD = REPO / "claude_code_sessions" / "skills" / "claude-code-sessions" / "SKILL.md"

CODE = """
import json, sys
from agent import skill_utils
fm = json.load(sys.stdin)
print(json.dumps({"limit": skill_utils.get_skill_desc_limit(),
                  "shown": skill_utils.extract_skill_description(fm),
                  "cut": skill_utils.is_skill_description_truncated_for_prompt(fm)}))
"""


def test_description_is_not_cut_in_the_skill_index():
    reason = hermes_missing_reason()
    if reason:
        pytest.fail(reason)
    frontmatter = YAML(typ="safe", pure=True).load(SKILL_MD.read_text(encoding="utf-8").split("---", 2)[1])
    (DEV / "test-homes").mkdir(exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="hermes-skill-desc-", dir=DEV / "test-homes"))
    try:
        run = subprocess.run([str(VENV_PYTHON), "-c", CODE], input=json.dumps(frontmatter), text=True,
                             env={**os.environ, "HERMES_HOME": str(home)}, cwd=hermes_cwd(),
                             capture_output=True, timeout=120)
        assert run.returncode == 0, run.stderr[-3000:]
    finally:
        shutil.rmtree(home, ignore_errors=True)
    out = json.loads(run.stdout.strip().splitlines()[-1])
    description = frontmatter["description"].strip()
    assert not out["cut"] and out["shown"] == description, (
        "Hermes shows %r of a %d-character description; its limit is %d" % (out["shown"], len(description), out["limit"]))
