FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ARG SQLITE_ENCRYPTION=false
RUN if [ "$SQLITE_ENCRYPTION" = "true" ]; then pip install --no-cache-dir --only-binary=:all: sqlcipher3==0.7.0; fi
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
COPY prepare_data.py ./
RUN groupadd --gid 10001 rental && useradd --uid 10001 --gid rental --no-create-home rental \
    && install -d -m 700 -o rental -g rental /data
USER rental
ENV PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["sh", "-c", "umask 077 && alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --reload"]
