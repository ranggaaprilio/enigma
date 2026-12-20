# Enigma sandbox image — shared by both sandbox providers so they cannot drift:
#   - Daytona:      ./daytona/build-snapshot.sh   (daytona snapshot create --dockerfile this)
#   - OpenSandbox:  ./sandbox/build-local-image.sh (podman/docker build -t enigma-sandbox:latest)
# Both run as the image's non-root `sandbox` user with home /home/sandbox, which is what the
# backend's SANDBOX_HOME (default /home/sandbox, core/config.py) assumes for either provider.
#
# Why the tools are baked in:
#   The dev-server preview bootstraps its tooling with a `curl … | sh` install (mise.run,
#   astral.sh). Inside a sandbox that curl is reset by the sandbox network
#   (curl: (35) Recv failure: Connection reset by peer), so the binary never lands on PATH and
#   the launch script exits 127. Installing at *build* time — when the build host has network —
#   removes the runtime download entirely.
#
# Base image: Debian 13 (trixie). The daytonaio/sandbox base was dropped to remove the vendor
# dependency; the packages it used to ship are installed explicitly here. The image must provide,
# at absolute paths the backend relies on: /usr/bin/chromium (verification screenshots),
# /usr/bin/python3 (port probes, CDP capture), git, openssh-client (SSH deploy keys), coreutils
# (`timeout`, `setsid`, `stat`, `mktemp`) and `ps` (procps).
ARG BASE_IMAGE=debian:trixie
FROM ${BASE_IMAGE}

# Root only for the package install, then straight back to the unprivileged user for every later
# layer (and the running sandbox). tmux serves the terminals; chromium backs the verification
# observation screenshots (AGENTS.md gotcha 31).
USER root
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        git openssh-client ca-certificates python3 chromium tmux curl procps coreutils; \
    rm -rf /var/lib/apt/lists/*; \
    git --version; tmux -V; /usr/bin/chromium --version; /usr/bin/python3 --version

# The non-root user the sandbox runs as. The name and home must stay in step with the backend's
# SANDBOX_HOME default (/home/sandbox) and the ~/.ssh paths it builds under it.
RUN useradd -m -u 1000 -s /bin/bash sandbox
USER sandbox

# Pin for reproducible snapshots; bump deliberately. Empty = latest at build time.
ARG MISE_VERSION=

# Install mise for the sandbox user. The build runs as the unprivileged `sandbox` user (home
# /home/sandbox) and cannot write to /usr/local/bin, so we use the installer's default location:
# $HOME/.local/bin/mise. That is exactly where the runtime launch script looks — it prepends
# $HOME/.local/bin to PATH before `command -v mise` — so the baked-in binary is found and the
# runtime curl is skipped.
RUN set -eux; \
    if [ -n "${MISE_VERSION}" ]; then export MISE_VERSION="${MISE_VERSION}"; fi; \
    curl -fsSL https://mise.run | sh; \
    "$HOME/.local/bin/mise" --version

# Install GitHub Spec Kit (the `specify` CLI) for Spec-Driven Development.
# Same rationale as mise: the install needs network, but the sandbox runtime egress is blocked.
# Bake the CLI in at build time; `specify init` scaffolds OFFLINE from templates bundled in the
# package. Pin SPEC_KIT_REF to a tagged release for reproducible snapshots.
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
ENV PATH="/home/sandbox/.local/bin:${PATH}"

# OPTIONAL — pre-warm the toolchain so the runtime `mise install` needs no network.
# The preview's `mise install` step still downloads runtimes (node, python, …) from the
# internet. If your sandbox egress is also blocked, COPY your project's mise config into the
# image and install the tools here so they're baked in:
#
#   COPY mise.toml /opt/enigma-tools/mise.toml
#   RUN cd /opt/enigma-tools && mise trust && mise install
#
# (Tools land in mise's shared cache and are reused by every sandbox.)
