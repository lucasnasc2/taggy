FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

VOLUME ["/app/music", "/app/logs"]
ENV FLASK_APP=wsgi.py
EXPOSE 5000

CMD ["python", "app.py"]