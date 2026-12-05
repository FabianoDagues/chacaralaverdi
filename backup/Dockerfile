ARG POSTGRES_MAJOR=18
FROM postgres:${POSTGRES_MAJOR}-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-boto3 python3-psycopg2 ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /backup
COPY run_backup.py .
ENTRYPOINT []
CMD ["python3", "/backup/run_backup.py"]
