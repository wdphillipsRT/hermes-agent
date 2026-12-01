"""Standalone real-child contract check; no pytest, network, or delivery dependencies.

Run: python3 tests/cron/check_script_metadata_offline.py
Scheduler/services are controlled integration seams; subprocess execution is real.
"""

import importlib.util
import os
from pathlib import Path
import re
import sys
import tempfile
import types
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
KEYS = ("HERMES_CRON_JOB_ID", "HERMES_CRON_MODEL", "HERMES_CRON_PROVIDER")


def module(name, **attributes):
    result = types.ModuleType(name)
    result.__dict__.update(attributes)
    return result


def check():
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        scripts = home / "scripts"
        scripts.mkdir()
        probe = scripts / "guard.py"
        probe.write_text(
            "import os, sys\n"
            f"actual = [os.environ.get(k) for k in {KEYS!r}]\n"
            "if actual != ['bound-job', 'bound-model', 'bound-provider']:\n"
            "    sys.exit('execution identity mismatch')\n"
            "print('accepted')\n",
            encoding="utf-8",
        )
        scheduler = module(
            "cron.scheduler", Path=Path, _get_hermes_home=lambda: home,
            _RUN_CLAIM_HEARTBEAT_SECONDS=60,
            heartbeat_run_claim=lambda *a, **kw: True,
        )
        seams = {
            "cron": module("cron", __path__=[], scheduler=scheduler),
            "cron.scheduler": scheduler,
            "cron.env_settings": module("cron.env_settings", cron_env_setting=lambda key: ""),
            "cron.jobs": module("cron.jobs", _ensure_cron_dir=lambda path: path.mkdir(exist_ok=True)),
            "cron.lifecycle_guard": module("cron.lifecycle_guard", _INTERPRETER_IMAGE_RE=re.compile(r"python(?:\d+(?:\.\d+)*)?$")),
            "hermes_cli": module("hermes_cli", __path__=[]),
            "hermes_cli._subprocess_compat": module("hermes_cli._subprocess_compat", windows_hide_flags=lambda: 0),
            "hermes_cli._startup_fast": module("hermes_cli._startup_fast", project_root_str=lambda: str(ROOT)),
            "tools": module("tools", __path__=[]),
            "tools.hosted_tool_policy": module("tools.hosted_tool_policy", host_feature_refusal=lambda *a: None),
            "tools.environments": module("tools.environments", __path__=[]),
            "tools.environments.local": module("tools.environments.local", build_subprocess_env=lambda **kw: dict(os.environ)),
            "agent": module("agent", __path__=[]),
            "agent.redact": module("agent.redact", redact_sensitive_text=lambda text: text),
        }
        with patch.dict(sys.modules, seams), patch.dict(os.environ, dict.fromkeys(KEYS, "stale")):
            spec = importlib.util.spec_from_file_location("cron.scheduler_script", ROOT / "cron/scheduler_script.py")
            script = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(script)
            script._get_script_timeout = lambda: 10
            before_env, before_cwd = dict(os.environ), Path.cwd()
            count = 0
            for owned in (False, True):
                for field in (None, "id", "model", "provider"):
                    job = dict(id="bound-job", model="bound-model", provider="bound-provider",
                               interpreter=sys.executable,
                               schedule={"kind": "once" if owned else "interval"},
                               run_claim={"by": "offline-owner"} if owned else None)
                    if field:
                        job[field] = "mismatch"
                    ok, output = script._run_job_script_with_claim_heartbeat(job, str(probe))
                    assert ok is (field is None), (owned, field, ok, output)
                    assert ("accepted" if field is None else "execution identity mismatch") in output
                    print(f"PASS owned={owned} field={field or 'matching'}")
                    count += 1
            assert dict(os.environ) == before_env
            assert Path.cwd() == before_cwd
            print(f"{count} real-child identity checks passed; no delivery performed")


if __name__ == "__main__":
    check()
