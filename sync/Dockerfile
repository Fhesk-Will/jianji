FROM python:3.12-slim
ARG PIP_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r requirements.txt
COPY app/ app/
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
