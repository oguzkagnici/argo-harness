FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN useradd --create-home --uid 10001 argo && mkdir /workspace /state && chown argo /workspace /state
WORKDIR /opt/argo
COPY pyproject.toml README.md ./
COPY argo/ argo/
RUN --mount=type=secret,id=ca_bundle if [ -s /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi; chmod -R a+rX argo && pip install --no-cache-dir . && rm -rf argo
COPY --chmod=0444 deploy/serve.py .
ENV ARGO_HOME=/state PYTHONDONTWRITEBYTECODE=1
USER 10001
WORKDIR /workspace
ENTRYPOINT ["python", "/opt/argo/serve.py"]
