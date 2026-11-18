# Environment verification — 2026-11-18

Branch: foundation/bootstrap. Module 1 and all approved v1.0.0 contracts are unchanged.

## Foundation handoff — current result

The user successfully configured standard Windows CPython 3.12 and manually ran pytest:
**6 passed, 1 deprecation warning**. The local .venv/pyvenv.cfg identifies CPython 3.12.10
under the user's Python312 installation. This is a user-verified test result, not an
agent rerun. The agent attempted `.venv/Scripts/python.exe -m pytest -q`; it failed with
`Unable to create process using '"C:\Users\synch\AppData\Local\Programs\Python\Python312\python.exe" -m pytest -q'`.

The required TestClient dependency `httpx>=0.28,<1` was already present in the root
development extra. It is retained and annotated rather than duplicated. Installed
Starlette 1.10.0 first imports httpx2, then supports an httpx fallback with the warning
`Using \`httpx\` with \`starlette.testclient\` is deprecated; install \`httpx2\` instead.`
Installed httpx is 0.28.1. This explains the reported warning; it is not a failing test.
No warning suppression, test weakening, framework downgrade, or unverified httpx2 migration
was introduced. A future dependency update can migrate and validate the preferred client.

Previously executed checks passed: Node contracts 5/5, frontend TypeScript, production
build, standard-library setup validation, and Docker Compose configuration (with the
documented host-config access warning). The user confirmed these results at handoff.
The four previously reported npm audit entries remain unresolved, as detailed below.
No PostgreSQL/SUMO integration success is claimed.

The user explicitly authorized the initial foundation commit using this manual Python
verification. The earlier commit deferrals and installation instructions below are
historical. Only intended project files are staged; virtual environments, environment
secrets, node_modules, caches, and build outputs are excluded. No remote or push is authorized.

## Latest retry after CPython installation

The user installed standard CPython. The following executables now exist:
`C:\Users\synch\AppData\Local\Programs\Python\Launcher\py.exe` and
`C:\Users\synch\AppData\Local\Programs\Python\Python312\python.exe`.
The current tool environment does not resolve `py` from PATH. Invoking the launcher
explicitly with `-3.12` and invoking python.exe directly both fail with **Access is denied**,
even after read permissions for both installation directories were granted. Thus the
actual interpreter version/platform could not yet be verified. This supersedes the
earlier finding below that the installation was absent.

No virtual environment was removed/recreated and no Python dependencies were installed
in this retry. Python unit/contract tests remain blocked on executable access. Reopen
the app after installation and verify `py -3.12` in a normal PowerShell session; if the
app still cannot execute it, the execution-permission issue must be resolved before
continuing. No system-wide configuration was changed.

Repeated independent verification: standard-library setup check passed using existing
MSYS2 Python; Node contract tests passed 5/5; TypeScript and production build passed;
Compose configuration validation passed with the existing Docker config-access warning.
Ignore checks confirmed .venv, .env, .env.production, node_modules and frontend dist are
excluded. The staged whitespace check passed; approved contracts have no unstaged changes.

Repeated compatible `npm audit fix --ignore-scripts` reported up to date; the refreshed
audit still reports four high findings and proposes the same breaking Vite downgrade.
No forced/major dependency changes were made. No commit was created because required
Python checks remain blocked. No remote or push was performed.

## Python blocker and installation steps

Only C:\msys64\ucrt64\bin\python.exe was found in PATH. No py launcher was found.
Standard CPython 3.12 was not found at the usual per-user, Program Files, or C:\Python312
locations, or in HKCU/HKLM PythonCore registry keys (including WOW6432Node).
An unregistered installation at an unknown custom path cannot be ruled out.
The existing MSYS2 virtual environment has been preserved; no Python installation or
system-wide configuration changes were made.

To install the requested standard CPython version yourself:

1. Open https://www.python.org/downloads/release/python-31210/ and download
   **Windows installer (64-bit)**. Python 3.12.10 is the final 3.12 release with
   traditional Windows installers; it is not the newest 3.12 security source release.
2. Run the installer, select **Customize installation**, and include **pip** and **venv**
   support (venv is included in the standard library). Keep the installation per-user:
   leave **Install for all users** unchecked. No PATH change is necessary when using
   the explicit executable path. Use the destination
   `C:\Users\synch\AppData\Local\Programs\Python\Python312`.
3. In a new PowerShell session, verify:

   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -c "import sys, sysconfig; print(sys.version); print(sys.executable); print(sysconfig.get_platform())"
   ```

   Expected: Python 3.12.10, the chosen installation path, and win-amd64 (not mingw).
4. Resume this task after installation, or provide the path to an existing standard
   CPython 3.12 executable. The next step is to recreate .venv with that interpreter,
   install the root dev extra plus all five editable Python modules, run pip check,
   and run pytest. Do not use the existing MSYS2 virtual environment for this step.

## Dependency security

Commands run: npm audit --json, npm ls picomatch vite fdir tinyglobby,
npm view picomatch version, npm outdated, npm audit fix --ignore-scripts.
Registry operations used the workspace cache and approved network access.
No --force operation was used.

Installed graph: Vite 7.3.8 → fdir 6.5.0 / tinyglobby 0.2.17 / picomatch 4.0.7.
The four high-severity audit entries represent one underlying advisory propagated
through the dependency graph, not four independent vulnerabilities:
https://github.com/advisories/GHSA-fc5q-39xc-vjpf (CVE-2026-112366).
Crafted repeated extglob patterns can cause excessive regular-expression backtracking
and block the Node event loop. The advisory lists <=4.0.7 affected and no patched version;
the registry's latest picomatch was 4.0.7. Compatible audit fix reported up to date and
left all four findings. The suggested Vite 6.2.7 downgrade is outside the approved
compatible update scope and was not applied. No major upgrades were performed.

In this scaffold these packages are development/build tooling, not imports of the React
application or Python API. There is no implemented application input path to glob patterns.
This limits the observed exposure but is not proof of non-exploitability. Avoid untrusted
glob configuration in build jobs, retain the dev server's loopback binding, and serve only
built static assets in deployments. Recheck the advisory before publishing the application.

## Checks (reported independently)

| Check | Result |
| --- | --- |
| python tests/check_setup.py | PASS: structure, JSON/TOML, Python syntax |
| .venv/bin/python.exe -m pytest tests/test_api.py tests/test_contracts.py | BLOCKED: No module named pytest; standard CPython unavailable |
| npm run test:contracts | PASS: 5/5 schema/fixture and negative-payload tests |
| npm run check:frontend | PASS: TypeScript |
| npm run build:frontend | PASS: TypeScript and Vite build |
| docker compose --env-file .env.example -f infrastructure/compose.yaml config --quiet | PASS, with host Docker config access warning |
| npm audit fix --ignore-scripts | Unresolved: 4 high severity findings; no compatible fix |

PostgreSQL and SUMO were not started or integration-tested. SUMO remains unverified/missing
as reported in the bootstrap. No claim of runtime integration is made.

## Git and scope

Expanded .gitignore for alternate virtual environments, environment secret variants,
local configuration, keys, caches, coverage, logs and editor state; .env.example remains
trackable. Staged 50 intended source/configuration/documentation files, and
`git diff --cached --check` passed. No virtual environment, secret environment file,
node_modules or build output is staged. The initial
commit is deferred until Python checks pass as requested. No commit hash exists, no remote
was created, and nothing was pushed. Changes in this pass are limited to ignore rules,
verification documentation, and any npm lock metadata normalization from compatible audit fix.
