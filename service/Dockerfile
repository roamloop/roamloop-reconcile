FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/roamloop
COPY requirements-ingress.txt ./
RUN python -m pip install --no-cache-dir --disable-pip-version-check --no-deps -r requirements-ingress.txt \
    && install -d -m 0700 -o 10001 -g 10001 /var/lib/roamloop
COPY LICENSE NOTICE ./
COPY roamloop_http/*.py ./roamloop_http/
USER 10001:10001
EXPOSE 8765
HEALTHCHECK --interval=15s --start-period=3s --timeout=4s --retries=3 \
    CMD ["python","-c","import http.client as h,sys;c=h.HTTPConnection('127.0.0.1',8765,timeout=2);c.request('GET','/healthz');r=c.getresponse();sys.exit(0 if r.status==200 and r.read()==b'{\"ok\":true}' else 1)"]
ENTRYPOINT ["python","-B","-m","roamloop_http"]
CMD ["serve","--asgi","--listen","0.0.0.0","--port","8765","--bindings","/config/bindings.json","--db","/var/lib/roamloop/inbox.sqlite"]
