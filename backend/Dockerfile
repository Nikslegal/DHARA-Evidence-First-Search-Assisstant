FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY backend/requirements.txt /tmp/requirements.txt
# Install CPU-only PyTorch to avoid unnecessary CUDA dependencies.
RUN python -m pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

# Install the remaining backend dependencies.
RUN python -m pip install --no-cache-dir -r /tmp/requirements.txt

RUN groupadd --system --gid 10001 dhara \
    && useradd --system --uid 10001 --gid dhara --home-dir /app dhara

COPY --chown=dhara:dhara backend/app /app/backend/app
COPY --chown=dhara:dhara backend/alembic /app/backend/alembic
COPY --chown=dhara:dhara backend/alembic.ini /app/backend/alembic.ini
COPY --chown=dhara:dhara backend/container_entrypoint.py /app/backend/container_entrypoint.py

USER dhara

EXPOSE 8000

ENTRYPOINT ["python", "backend/container_entrypoint.py"]
CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
