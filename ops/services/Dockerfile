# One image for all Python services and the dashboard. Compose starts each with its own command.
FROM node:24-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard ./
RUN npm run build

FROM python:3.12-slim AS python
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Only the files that list the dependencies, so a change in the code doesn't reinstall them all.
FROM python AS manifests
COPY pyproject.toml uv.lock /app/
COPY libs /app/libs
COPY services /app/services
RUN find /app -type f ! -name pyproject.toml ! -name uv.lock -delete && find /app -type d -empty -delete

FROM python AS build
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore uv==0.13.9
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /app
COPY --from=manifests /app ./
RUN uv sync --locked --no-dev --all-packages --no-install-workspace
COPY libs ./libs
COPY services ./services
RUN uv sync --locked --no-dev --all-packages --no-editable

FROM python
RUN useradd --system --uid 10001 --home-dir /nonexistent hub && install -d -o hub -g hub /data /data/archive /data/erp
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY --from=dashboard /dashboard/dist ./dashboard
COPY specs/d96a ./specs/d96a
COPY specs/syntax3 ./specs/syntax3
COPY --chmod=755 ops/services/entrypoint.sh /entrypoint.sh
ENV PATH=/app/.venv/bin:$PATH
ENTRYPOINT ["/entrypoint.sh"]
