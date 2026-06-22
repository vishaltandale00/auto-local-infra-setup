# The universal event-driven device simulator. One image, many device
# personalities, selected at runtime by the DEVICE_PROFILE environment variable.
FROM python:3.12-slim

# paho-mqtt is optional (IoT telemetry); the sim degrades gracefully without it.
RUN pip install --no-cache-dir paho-mqtt==2.1.0

WORKDIR /app
COPY device_sim.py /app/device_sim.py

EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; \
  sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=2) else 1)"

CMD ["python", "-u", "device_sim.py"]
