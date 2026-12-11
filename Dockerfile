FROM python:3.14.11-slim-trixie@sha256:4f5e968fa5626f4e8cd05b669f930d985d25643c98017d71e4a013f42c5debe0 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

FROM base AS build
ENV PYTHONPATH=/opt/dealwatch
COPY requirements.txt requirements-build.txt ./
RUN python -m pip install --no-cache-dir --require-hashes -r requirements-build.txt \
    && python -m pip install --no-cache-dir --no-compile --no-build-isolation --require-hashes \
      --target /opt/dealwatch -r requirements.txt
COPY manage.py .
COPY config/ config/
COPY monitoring/ monitoring/
COPY alerts/ alerts/
COPY templates/ templates/
COPY static/ static/
RUN python manage.py collectstatic --noinput --settings=config.validation

FROM build AS release-files
RUN rm -r /app/monitoring/tests \
    && rm -f /app/alerts/tests.py /app/alerts/test_*.py /app/config/tests.py /app/config/test_*.py

FROM base AS runtime
ENV PYTHONPATH=/opt/dealwatch TMPDIR=/tmp
COPY --from=build /opt/dealwatch /opt/dealwatch
COPY --from=release-files /app/manage.py /app/manage.py
COPY --from=release-files /app/config /app/config
COPY --from=release-files /app/monitoring /app/monitoring
COPY --from=release-files /app/alerts /app/alerts
COPY --from=release-files /app/templates /app/templates
COPY --from=release-files /app/static /app/static
COPY --from=release-files /app/staticfiles /app/staticfiles
RUN mkdir -p /app/.local/data /app/.local/telegram /app/.local/backups
USER 1000:1000

FROM runtime AS test
COPY --from=build /app/config/tests.py /app/config/test_*.py /app/config/
COPY --from=build /app/alerts/tests.py /app/alerts/test_*.py /app/alerts/
COPY --from=build /app/monitoring/tests /app/monitoring/tests

FROM runtime AS production
