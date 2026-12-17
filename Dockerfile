FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /opt/parcelcut
COPY requirements.lock ./
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.lock \
    && mkdir /var/lib/parcelcut && chown 10001:10001 /var/lib/parcelcut && chmod 700 /var/lib/parcelcut
COPY app/ app/
COPY engine/ engine/
COPY parcelcut_sdk/ parcelcut_sdk/
COPY LICENSE NOTICE.md ./
USER 10001:10001
EXPOSE 8377
CMD ["python","-m","uvicorn","app.server:factory","--factory","--host","0.0.0.0","--port","8377","--no-proxy-headers","--no-access-log","--limit-concurrency","64"]
