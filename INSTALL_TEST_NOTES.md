# ModelRouter 0.1.0 — clean-machine install test

Purpose: verify the built distribution installs and starts on a clean
machine before the repository is published. These instructions are
generic Linux; any machine that meets the prerequisites below works.
Nothing here touches an existing runtime configuration, and nothing is
synchronized.

## Prerequisites

- A Linux machine (tested pattern: any systemd-free or systemd distro;
  no root required).
- Python **3.11+** with `venv` available. On Debian/Ubuntu, if
  `python3 -m venv` fails with `ModuleNotFoundError: No module named
  'ensurepip'`, install `python3-venv` (`sudo apt install python3-venv`),
  or create the venv with `python3 -m venv --without-pip ~/mr-test-venv`
  and bootstrap pip with
  `curl -fsSL https://bootstrap.pypa.io/get-pip.py | python -`.
- Outbound HTTPS to PyPI (dependency install only).
- The wheel file, transferred by any available means (NFS mount, `scp`,
  USB stick, browser download).

## Artifact

- Wheel: `model_router-0.1.0-py3-none-any.whl`
- Source: `model_router-0.1.0.tar.gz`
- Copy the wheel to the target machine by whichever transfer route you
  have (e.g. `scp`, shared mount, or direct download).

## Install steps (any Linux)

```bash
# 1. Use a fresh venv (do not reuse an existing project environment).
python3 -m venv ~/mr-test-venv
source ~/mr-test-venv/bin/activate

# 2. Install the wheel (dependencies come from PyPI).
python -m pip install /path/to/model_router-0.1.0-py3-none-any.whl

# 3. Confirm the console entry point and imports work.
model-router --help
python -c "import model_router; print(model_router.__version__)"   # -> 0.1.0

# 4. Write a minimal no-credential test config (loopback, no secrets).
install -d -m 700 ~/.config/model-router
cat > ~/.config/model-router/mr_test.yaml <<'YAML'
server:
  host: 127.0.0.1
  port: 18924
backends:
  local:
    adapter: openai_compatible
    base_url: http://127.0.0.1:1234/v1
aliases:
  LocalTest:
    backend: local
    model: test-model-id
YAML

# 5. Start it (foreground; Ctrl-C to stop).
model-router --config ~/.config/model-router/mr_test.yaml

# 6. In a second terminal, verify:
curl -fsS http://127.0.0.1:18924/healthz
#   expected: {"status":"ok"}
curl -fsS http://127.0.0.1:18924/v1/models
#   expected: {"object":"list","data":[{"id":"LocalTest",...}]}
#   /v1/models lists configured aliases only — it does not validate
#   upstream reachability or account-level access to the model.

# 7. Clean up when done:
deactivate
rm -rf ~/mr-test-venv
rm ~/.config/model-router/mr_test.yaml
```

## What to report back

1. `model-router --help` printed the usage text.
2. `healthz` returned `{"status":"ok"}`.
3. `/v1/models` listed `LocalTest`.
4. Any warnings or errors from the pip install step.

No live model call is needed for this test — the upstream at
127.0.0.1:1234 need not exist; only local startup, health, and model
listing are being verified.
