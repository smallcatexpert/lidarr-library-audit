# Working on lidarr-library-audit

## Repository checks and documentation

Keep the exporter and both audits read-only with respect to Lidarr and media. Trace inventory fields from `lidarr_snapshot.py` through `lidarr_snapshot_audit.py` and `studio_coverage.py`. Preserve privacy for inventory, reports, caches, contact details and local paths.

Document CLI arguments, dependencies, installation, supported versions, Docker access, music paths, cache defaults, offline behavior and report column meanings. Update command examples with behavior changes.

Run each script with `python3 -B SCRIPT --help` and compare flags to examples. Test changed reports on synthetic snapshots with an isolated output directory and offline cache. Check CSV headers and avoid live requests during fixture tests.

## Every pull request

For every pull request, review README.md and all affected documentation against the proposed source and configuration. Update them in the same PR whenever functionality, configuration, dependencies, architecture or usage changes. Never change working settings just to match prose.

Remove obsolete claims and distinguish plans from implemented behavior. Keep the README concise and organized. Use inventory tables where useful and link longer guides separately. Never expose credentials, tokens, passwords, API keys or other secrets in examples, diffs, logs or PRs.

Before completion, verify paths, links and examples, run the relevant checks above and review the staged diff for secrets. Run `git diff --cached --check`. In the PR description summarize documentation updates or briefly explain why none were needed. Report checks and any validation gaps.
