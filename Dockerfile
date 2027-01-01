FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CCE_DATA_DIR=/var/lib/cce
WORKDIR /opt/cce
COPY requirements-core.txt requirements.txt requirements-prod.txt requirements-aws.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements-prod.txt \
    && python -m pip check \
    && groupadd --gid 10001 cce \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin cce \
    && install -d -o cce -g cce -m 0700 /var/lib/cce /run/cce
COPY app.py config.py gunicorn.conf.py wsgi.py init_db.py docker/healthcheck.py docker/start_aws.py ./
COPY CCE/ CCE/
COPY migrations/ migrations/
COPY templates/ templates/
COPY static/ static/
USER 10001:10001
VOLUME ["/run/cce"]
EXPOSE 8443
HEALTHCHECK --interval=15s --timeout=6s --start-period=15s --retries=3 CMD ["python","healthcheck.py"]
CMD ["gunicorn", "-c", "gunicorn.conf.py", "--bind", "0.0.0.0:8443", "wsgi:production_app()"]
