FROM python:3.11-slim

WORKDIR /app

COPY backend/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Queda abierta a la red: solo la versión pública, que no deja modificar nada ni ver datos de nadie.
ENV VIGIA_PUBLICO=1

EXPOSE 8000

CMD ["uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "8000"]
