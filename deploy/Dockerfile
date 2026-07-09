FROM python:3.11-slim

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    wget curl gnupg tesseract-ocr libtesseract-dev \
    poppler-utils libgl1-mesa-glx libglib2.0-0 \
    xvfb x11-utils libxss1 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

# Install Chromium for Playwright
RUN pip install playwright && playwright install chromium --with-deps

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY . .

# Create runtime directories
RUN mkdir -p logs screenshots kg_data downloads

# Non-root user
RUN useradd -m -u 1001 agentui && chown -R agentui:agentui /app
USER agentui

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1
ENV DISPLAY=:99

EXPOSE 8000

# Start with Xvfb for desktop automation support
CMD ["sh", "-c", "Xvfb :99 -screen 0 1920x1080x24 &\n    uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 1"]
