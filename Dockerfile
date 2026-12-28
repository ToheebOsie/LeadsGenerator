FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATABASE_PATH=/app/data/leads.sqlite3 \
    RAILWAY_VOLUME_MOUNT_PATH=/app/data

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN python -m compileall -q leadfinder start_railway.py

EXPOSE 8000
CMD ["python", "start_railway.py"]
