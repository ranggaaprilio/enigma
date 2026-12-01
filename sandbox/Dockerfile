# Enigma sandbox image — shared by both sandbox providers so they cannot drift:
#   - Daytona:      ./daytona/build-snapshot.sh   (daytona snapshot create --dockerfile this)
#   - local Docker: ./sandbox/build-local-image.sh (docker/podman build -t enigma-sandbox:latest)
# Both run as the base image's non-root `daytona` user with home /home/daytona, which is
# what the backend's DAYTONA_SANDBOX_HOME assumes for either provider.
#
# Why this exists:
#   The dev-server preview (backend/app/services/dev_server.py) bootstraps its tooling
#   with a `curl … | sh` install: it downloads `mise` via `curl -fsSL https://mise.run | sh`.
#   Inside the stock `daytonaio/sandbox` image that curl is reset by the sandbox
#   network (curl: (35) Recv failure: Connection reset by peer), so the binary
#   never lands on PATH and the launch script exits 127. Baking it into the image at
#   *build* time — when the build host has network — removes the runtime download
#   entirely: the launch script's `command -v …` succeeds and the curl branch is
#   skipped.
#
# Base image already provides: Linux shell, Git, Python 3, and the process/network
# utilities the backend relies on for commands and port detection.
#
# SSH deploy keys (backend/app/services/repositories.py, ``_run_ssh_git``) additionally
# need an OpenSSH client on PATH. The backend reports "SSH client is not available in this
# sandbox image" when ``ssh`` is missing; if the base snapshot ever drops it, install
# ``openssh-client`` here (requires a root build stage) and optionally pre-seed
# ~/.ssh/known_hosts for github.com / gitlab.com / bitbucket.org.
ARG BASE_SNAPSHOT=daytonaio/sandbox:0.8.0
FROM ${BASE_SNAPSHOT}

# tmux was added for the terminals of the Docker runtime (removed after v0.1.0) and stays
# available in every sandbox; the base already ships git, openssh-client, GNU
# coreutils `timeout` and `setsid`. Root only for the package install, then straight back
# to the unprivileged user every later layer (and the running sandbox) uses.
USER root
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends tmux; \
    rm -rf /var/lib/apt/lists/*; \
    tmux -V
USER daytona

# Pin for reproducible snapshots; bump deliberately. Empty = latest at build time.
ARG MISE_VERSION=

# Install mise for the sandbox user. The Docker build runs as the unprivileged
# `daytona` user (home /home/daytona) and cannot write to /usr/local/bin, so we use
# the installer's default location: $HOME/.local/bin/mise. That is exactly where the
# runtime launch script looks — it prepends $HOME/.local/bin to PATH before
# `command -v mise` — so the baked-in binary is found and the runtime curl is skipped.
RUN set -eux; \
    if [ -n "${MISE_VERSION}" ]; then export MISE_VERSION="${MISE_VERSION}"; fi; \
    curl -fsSL https://mise.run | sh; \
    "$HOME/.local/bin/mise" --version

# Install GitHub Spec Kit (the `specify` CLI) for Spec-Driven Development.
# Same rationale as mise above: the install needs network, but the sandbox
# runtime egress is blocked. Bake the CLI in at build time; `specify init` afterwards
# scaffolds .specify/ and specs/ OFFLINE from templates bundled in the package, so the
# SDD workflow (docs/improvement-epics/01-spec-driven-development.md) works at runtime.
# uv tool install drops the `specify` entry point into $HOME/.local/bin, which is exactly
# where the runtime PATH (set below) looks. Pin SPEC_KIT_REF to a tagged release for
# reproducible snapshots; empty = latest at build time. Pinned so the runtime
# `specify init --integration generic ...` (backend/app/services/speckit.py) stays in sync
# with the installed CLI surface and doesn't drift on upstream breaking changes.
ARG SPEC_KIT_REF=v0.11.9
RUN set -eux; \
    curl -fsSL https://astral.sh/uv/install.sh | sh; \
    if [ -n "${SPEC_KIT_REF}" ]; then \
      SRC="git+https://github.com/github/spec-kit.git@${SPEC_KIT_REF}"; \
    else \
      SRC="git+https://github.com/github/spec-kit.git"; \
    fi; \
    "$HOME/.local/bin/uv" tool install specify-cli --from "${SRC}"; \
    "$HOME/.local/bin/specify" check || true

# Put mise and the other user-local tools on PATH for non-login shells too, so tools
# resolved by `mise install` are visible without sourcing a profile.
# Home is /home/daytona (daytona_sandbox_home).
ENV PATH="/home/daytona/.local/bin:${PATH}"

# OPTIONAL — pre-warm the toolchain so the runtime `mise install` needs no network.
# The preview's `mise install` step still downloads runtimes (node, python, …) from
# the internet. If your sandbox egress is also blocked, COPY your project's mise
# config into the image and install the tools here so they're baked in:
#
#   COPY mise.toml /opt/enigma-tools/mise.toml
#   RUN cd /opt/enigma-tools && mise trust && mise install
#
# (Tools land in mise's shared cache and are reused by every sandbox.)
