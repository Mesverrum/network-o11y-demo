FROM python:3.12-slim

RUN pip install --no-cache-dir pyyaml==6.0.2

# Docker CLI, used later by APPLY_COMMAND to bring up ktranslate group services.
COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker

WORKDIR /app
COPY reconciler.py /app/reconciler.py
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "/app/reconciler.py"]
