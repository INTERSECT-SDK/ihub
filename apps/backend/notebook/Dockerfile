ARG JUPYTERHUB_VERSION=5.4.2
FROM quay.io/jupyterhub/singleuser:${JUPYTERHUB_VERSION}

# The sync session manager: downloads a project's files before its kernel starts.
COPY --chown=1000:100 pyproject.toml ihub_sync.py /tmp/ihub_sync/
RUN pip install --no-cache-dir --no-deps /tmp/ihub_sync

# Replaces the base image's server config. Baked in so Compose and Kubernetes
# need no shared config volume or ConfigMap.
COPY jupyter_server_config.py /etc/jupyter/jupyter_server_config.py
