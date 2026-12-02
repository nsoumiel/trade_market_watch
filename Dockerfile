FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 1000 --create-home watcher && mkdir /data && chown watcher:watcher /data
COPY app ./app
USER watcher
EXPOSE 8080
CMD ["python", "-m", "app.web"]
