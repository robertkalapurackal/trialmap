# Pin to an explicit Debian release and image digest so the base never silently
# changes. Dependabot (docker ecosystem) bumps the digest.
FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017

# ── SSL proxy fix (optional) ──────────────────────────────────────────────────
# Standard networks: nothing to do, leave CA_CERT unset.
# Networks with an SSL-intercepting proxy: export your CA bundle once and
# set CA_CERT in your shell before running podman/docker compose:
#
#   export CA_CERT=$(security find-certificate -a -p /Library/Keychains/System.keychain)
#   podman compose -f app/demo/docker-compose.yml up --build
#
# app/demo/docker-compose.yml passes CA_CERT into the build automatically (see args section).
ARG CA_CERT=""
RUN if [ -n "$CA_CERT" ]; then \
      printf '%s\n' "$CA_CERT" >> /etc/ssl/certs/ca-certificates.crt; \
    fi

# ── System packages ───────────────────────────────────────────────────────────
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

# ── Non-root user (security) ──────────────────────────────────────────────────
RUN groupadd --gid 1000 trialmap \
 && useradd --uid 1000 --gid trialmap --shell /sbin/nologin --create-home trialmap

WORKDIR /trialmap

# Suppress the "running pip as root" warning — intentional in this container.
ENV PIP_ROOT_USER_ACTION=ignore

# ── Install trialmap SDK from source (before PyPI release) ───────────────────
# hatch-vcs fallback-version = "0.0.0" handles the missing .git gracefully.
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src/ ./src/
RUN pip install --no-cache-dir ".[pandas]"

# ── Install demo app dependencies ─────────────────────────────────────────────
COPY app/demo/requirements.txt ./demo_requirements.txt
RUN pip install --no-cache-dir -r demo_requirements.txt

# ── Copy demo app and hand ownership to the non-root user ────────────────────
COPY app/demo/ ./app/
RUN mkdir -p /data && chown -R trialmap:trialmap /trialmap /data

WORKDIR /trialmap/app
USER trialmap

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8501/_stcore/health || exit 1

CMD ["streamlit", "run", "app.py", \
     "--server.port=8501", \
     "--server.address=0.0.0.0", \
     "--server.headless=true", \
     "--browser.gatherUsageStats=false"]
