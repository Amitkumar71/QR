FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends libzbar0 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["gunicorn", "app:create_app()", "--workers", "1", "--threads", "4", "--bind", "0.0.0.0:5000", "--timeout", "120"]
