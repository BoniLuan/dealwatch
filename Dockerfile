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

FROM base AS runtime
ENV PYTHONPATH=/opt/dealwatch TMPDIR=/tmp
COPY --from=build /opt/dealwatch /opt/dealwatch
COPY --from=build /app/manage.py /app/manage.py
COPY --from=build /app/config /app/config
COPY --from=build /app/monitoring /app/monitoring
COPY --from=build /app/alerts /app/alerts
COPY --from=build /app/templates /app/templates
COPY --from=build /app/static /app/static
COPY --from=build /app/staticfiles /app/staticfiles
RUN mkdir -p /app/.local/data /app/.local/telegram /app/.local/backups
USER 1000:1000
