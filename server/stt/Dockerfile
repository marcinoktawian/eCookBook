FROM python:3.12-slim
# Pinned: faster-whisper 1.2.1 is the version tested on pi-nas (Raspberry Pi 5) with the E1001 mic.
RUN pip install --no-cache-dir faster-whisper==1.2.1
COPY stt.py /app/stt.py
CMD ["python", "-u", "/app/stt.py"]
