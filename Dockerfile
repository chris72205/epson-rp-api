# Container image for network mode: the printer is reached over TCP
# (PRINTER_HOST), so no USB libraries or device access are included.
FROM python:3.13-slim

# Bytecode is compiled at build time (pip does it for dependencies, compileall
# below for the app), so skip write attempts at runtime: the app user cannot
# write to /app anyway.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY printapi/ printapi/
RUN python -m compileall -q printapi

# -m gives the user a home directory, which python-escpos needs for its
# capabilities cache.
RUN useradd -m -u 1000 app
USER app

EXPOSE 8080

# Checks that the HTTP service answers; printer reachability is reported in
# the /status body, not by this check.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8080') + '/status', timeout=4)"]

CMD ["python", "-m", "printapi"]
