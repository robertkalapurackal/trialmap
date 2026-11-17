# Pin to an explicit Debian release so the base never silently changes.
FROM python:3.12-slim-bookworm

# ── Corporate SSL proxy fix ───────────────────────────────────────────────────
# If your network uses SSL inspection (Netskope, Zscaler, etc.), populate
# app/demo/corp-ca.pem with your corporate CA cert bundle ONCE:
#
#   macOS Keychain:
#     security find-certificate -a -p /Library/Keychains/System.keychain \
#       > app/demo/corp-ca.pem
#
# Leave the file empty (or don't change it) on a standard network.
# podman compose up --build then just works every time — no extra flags.
COPY app/demo/corp-ca.pem /tmp/corp-ca.pem
RUN if [ -s /tmp/corp-ca.pem ]; then \
      cat /tmp/corp-ca.pem >> /etc/ssl/certs/ca-certificates.crt; \
    fi && rm /tmp/corp-ca.pem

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
