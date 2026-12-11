FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MPLCONFIGDIR=/tmp/marine-matplotlib \
    DATABASE_PATH=/state/routes.sqlite3

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --system app && useradd --system --gid app --no-create-home app \
    && mkdir /state && chown app:app /state
COPY marine_route ./marine_route
COPY data ./data
USER app
CMD ["python", "-m", "marine_route.bot"]
