FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app --home /home/app app

COPY requirements.lock ./
RUN pip install --no-cache-dir --requirement requirements.lock

COPY app.py api_client.py navigation.py styles.py ./
COPY components ./components
COPY pages ./pages
RUN chown -R app:app /app /home/app

USER app

EXPOSE 8501

CMD ["streamlit", "run", "app.py", \
     "--server.address", "0.0.0.0", "--server.port", "8501", "--server.headless", "true"]
