# Cron script metadata verification

From the repository root, run the focused suite with the provisioned test runtime:

```sh
scripts/run_tests.sh tests/cron/test_script_job_metadata.py tests/cron/test_script_claim_heartbeat.py tests/cron/test_cron_script.py tests/cron/test_cron_workdir.py tests/cron/test_cron_no_agent.py tests/cron/test_cron_prompt_injection.py tests/cron/test_monitor_kind.py tests/cron/test_cron_cancel.py
```

Prerequisites: the checkout's PM-managed test interpreter and test dependencies,
including pytest (see `tests/AGENTS.md`). No new dependencies are required.

A standalone check needs only system Python and a writable temporary directory:

```sh
python3 tests/cron/check_script_metadata_offline.py
```

If the host has no writable system temporary directory, set `TMPDIR` to a writable
scratch directory inside this disposable project.

Validation for this revision:

- The inline prompt workdir test double now accepts `job` and asserts it receives
  the exact dispatched dictionary, while retaining the configured workdir check.
- All eight offline real-child cases passed: matching metadata acceptance and
  separate ID, model, and provider mismatch rejection on both ordinary and owned
  one-shot paths. The check also asserts unchanged parent environment and cwd.
- The same offline check against the original `4534212d` script module failed on
  matching ordinary metadata with `execution identity mismatch`, proving the
  regression red. The baseline was loaded from a scratch copy; Git was unchanged.
- The eight-file canonical command above was attempted but could not start tests.
  System Python lacks pytest; provisioning pinned uv 0.13.5 failed DNS resolution
  for both download hosts. No fresh canonical pass count is claimed.

The offline check loads the actual script runner with controlled seams for
scheduler services, host policy, sanitizer, and redaction. It does not validate
those services or replace the canonical suite's concurrency, missing metadata,
legacy no-job, custom interpreter, inline prompt, and cached-result coverage.

The production fix already present in this checkout supplies job metadata after
sanitization and interpreter overlays, clearing absent or invalid fields without
resolving defaults. Both claim paths, inline prompt fallback, and monitor script
collection use the same runner. This revision changes the stale test double and
these validation instructions; no additional production change was needed.
