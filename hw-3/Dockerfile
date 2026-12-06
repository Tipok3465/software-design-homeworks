FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY vyshbuild ./vyshbuild
ARG SERVICE
ENV SERVICE=${SERVICE}
CMD ["sh", "-c", "exec python -m uvicorn vyshbuild.$SERVICE:app --host 0.0.0.0 --port 8000"]
