FROM python:3.12-slim
WORKDIR /sim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sim ./sim
COPY tests ./tests
EXPOSE 9000
CMD ["uvicorn", "sim.main:app", "--host", "0.0.0.0", "--port", "9000"]
