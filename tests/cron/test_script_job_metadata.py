"""Cron execution metadata belongs to each script child, never the scheduler process."""

import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


ENV_KEYS = ("HERMES_CRON_JOB_ID", "HERMES_CRON_MODEL", "HERMES_CRON_PROVIDER")


@pytest.fixture
def script_env(tmp_path, monkeypatch):
    from cron import scheduler_script as script

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    probe = scripts / "metadata.py"
    probe.write_text(
        "import json, os, sys\n"
        f"print(json.dumps({{'metadata': [os.environ.get(k) for k in {ENV_KEYS!r}], "
        "'cwd': os.getcwd(), 'python': sys.executable}))\n",
        encoding="utf-8",
    )
    for key in ENV_KEYS:
        monkeypatch.setenv(key, "inherited-stale")
    monkeypatch.setattr(script, "_get_script_timeout", lambda: 10)
    return script, probe


@pytest.mark.parametrize("owned", [False, True])
def test_concurrent_script_jobs_keep_metadata_local(script_env, monkeypatch, owned):
    script, probe = script_env
    barrier = threading.Barrier(2)
    original_argv = script._script_argv

    def synchronized_argv(path, interpreter):
        argv, overlay, error = original_argv(path, interpreter)
        # Metadata must win even over an interpreter overlay.
        overlay.update(dict.fromkeys(ENV_KEYS, "overlay-stale"))
        barrier.wait(timeout=10)
        return argv, overlay, error

    monkeypatch.setattr(script, "_script_argv", synchronized_argv)
    jobs = [
        {"id": f"job-{i}", "model": f" model {i} ", "provider": f"provider-{i}",
         "interpreter": sys.executable,
         "schedule": {"kind": "once" if owned else "interval"},
         "run_claim": {"by": "owner"} if owned else None}
        for i in range(2)
    ]
    before_env, before_cwd = dict(os.environ), Path.cwd()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(script._run_job_script_with_claim_heartbeat,
                               job, str(probe), workdir=str(probe.parent.parent))
                   for job in jobs]
        results = [future.result(timeout=15) for future in futures]
    for job, (ok, output) in zip(jobs, results):
        assert ok, output
        data = json.loads(output)
        assert data["metadata"] == [job[k] for k in ("id", "model", "provider")]
        assert data["cwd"] == str(probe.parent.parent)
        assert Path(data["python"]).resolve() == Path(sys.executable).resolve()
    assert dict(os.environ) == before_env
    assert Path.cwd() == before_cwd


@pytest.mark.parametrize("job", [None, {}, {"id": "", "model": None, "provider": 42},
                                  {"id": False, "model": [], "provider": {}}])
def test_missing_metadata_clears_inherited_values(script_env, monkeypatch, job):
    script, probe = script_env
    original_argv = script._script_argv

    def overlaid_argv(path, interpreter):
        argv, overlay, error = original_argv(path, interpreter)
        overlay.update(dict.fromkeys(ENV_KEYS, "overlay-stale"))
        return argv, overlay, error

    monkeypatch.setattr(script, "_script_argv", overlaid_argv)
    kwargs = {} if job is None else {"job_metadata": job}
    before = dict(os.environ)
    ok, output = script._run_job_script(str(probe), interpreter=sys.executable, **kwargs)
    assert ok, output
    assert json.loads(output)["metadata"] == [None, None, None]
    assert dict(os.environ) == before


def test_inline_prompt_script_metadata_and_cached_result(script_env, monkeypatch):
    from cron import scheduler_prompt as prompt

    script, probe = script_env
    job = {"id": "inline", "model": "configured-model", "provider": "configured-provider",
           "script": str(probe), "interpreter": sys.executable, "prompt": "Analyze data"}
    # Keep prompt assembly local: no upstream jobs, notepad, or injection scanner dependencies.
    monkeypatch.setattr(prompt, "_inject_context_from", lambda job, text: (text, False))
    monkeypatch.setattr(prompt, "_scan_assembled_cron_prompt", lambda text, *a, **kw: text)
    from cron import notepad
    monkeypatch.setattr(notepad, "render_notepad_section", lambda job_id: "")
    assembled = prompt._build_job_prompt(job)
    assert json.dumps([job[k] for k in ("id", "model", "provider")]) in assembled

    def unexpected_run(*args, **kwargs):
        pytest.fail("cached pre-run result must not execute the script again")

    monkeypatch.setattr(script, "_run_job_script", unexpected_run)
    assert "cached data" in prompt._build_job_prompt(job, prerun_script=(True, "cached data"))


def test_monitor_collection_script_receives_job_metadata(script_env):
    from cron.monitor import _run_monitor_source

    _, probe = script_env
    job = {"id": "monitor", "model": "monitor-model", "provider": "monitor-provider",
           "monitor_script": str(probe), "interpreter": sys.executable}
    ok, output = _run_monitor_source(job)
    assert ok, output
    assert json.loads(output)["metadata"] == [job[k] for k in ("id", "model", "provider")]


@pytest.mark.parametrize("field", ["id", "model", "provider"])
def test_invalid_field_does_not_drop_other_metadata(script_env, field):
    script, probe = script_env
    job = {"id": "job", "model": " model ", "provider": "provider"}
    job[field] = None
    ok, output = script._run_job_script(str(probe), interpreter=sys.executable, job_metadata=job)
    assert ok, output
    assert json.loads(output)["metadata"] == [job[k] for k in ("id", "model", "provider")]


@pytest.mark.parametrize("field", [None, "id", "model", "provider"])
@pytest.mark.parametrize("owned", [False, True])
def test_child_can_enforce_bound_execution_identity(script_env, field, owned):
    """Local consumer contract; the external governed AI News guard is not in this repo.

    Exercise rejection in a real child without importing a delivery client or sending data.
    """
    script, probe = script_env
    bound = {"id": "bound-job", "model": "bound-model", "provider": "bound-provider"}
    probe.write_text(
        "import os, sys\n"
        f"expected = {list(bound.values())!r}\n"
        f"actual = [os.environ.get(k) for k in {ENV_KEYS!r}]\n"
        "if actual != expected:\n"
        "    sys.exit('execution identity mismatch')\n"
        "print('accepted')\n",
        encoding="utf-8",
    )
    job = {**bound, "interpreter": sys.executable,
           "schedule": {"kind": "once" if owned else "interval"},
           "run_claim": {"by": "owner"} if owned else None}
    if field is not None:
        job[field] = "different"
    ok, output = script._run_job_script_with_claim_heartbeat(job, str(probe))
    assert ok is (field is None)
    assert ("accepted" if field is None else "execution identity mismatch") in output
