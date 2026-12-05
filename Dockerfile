# Co-op Alchemy in a container: Python, the packages in requirements.txt (Pydantic) and this folder.
#
# Built and run on Docker Desktop for Windows (2026-11-07, before the packages were added; not rebuilt since): the image builds, runs as the non-root user below, reports healthy,
# keeps accounts and solo progress in /data across a restart, and serves element pictures. Not yet tried on the real server.
# test_deploy_files.py also checks that every option used below exists (the supervisor's, and the server's after "--").
#
# Data (accounts, saved games, logs, and the private recipe book, prize pool and pictures: /data/recipes.json,
# /data/challenge_pool.json and /data/elements) lives in
# the /data volume, never in the image. Extra server options can be added after the
# image name (docker run ... coop-alchemy --trusted-proxy 172.16.0.0/12) or as `command:` in docker-compose.yml.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ALCHEMY_DATA_DIR=/data
WORKDIR /app
RUN useradd --create-home --uid 10001 alchemy && mkdir /data && chown alchemy /data
# first, on its own, so a code change does not install them again
COPY requirements.txt /app/
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements.txt
COPY --chown=alchemy . /app
USER alchemy

VOLUME /data
EXPOSE 8000

# Healthy when the server answers its own health endpoint. (Docker only reports an unhealthy container; the supervisor below is
# what restarts a server that crashed or stopped answering, and it saves running games when the container is stopped.)
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# The supervisor (ops/supervise.py) runs the server with every data file in /data, restarts it if it crashes or hangs, and makes
# the daily backup and summary in /data. Options after "--" go to the server; docker-compose.yml's `command:` adds more.
ENTRYPOINT ["python", "ops/supervise.py", "run", "--live-dir", "/app", "--data-dir", "/data", "--host", "0.0.0.0", "--port", "8000", \
            "--backups-dir", "/data/backups", "--summaries-dir", "/data/summaries", "--no-keep-awake", "--", \
            "--recipes", "/data/recipes.json", "--elements-dir", "/data/elements", "--pool-file", "/data/challenge_pool.json", "--nerds-file", "/data/nerds.json"]
CMD []
