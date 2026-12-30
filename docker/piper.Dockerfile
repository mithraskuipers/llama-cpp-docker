FROM python:3.12-slim
RUN python -m pip install --no-cache-dir "piper-tts[http]==1.9.3"
COPY piper-start.sh /opt/piper-start.sh
RUN sed -i 's/\r$//' /opt/piper-start.sh
CMD ["sh", "/opt/piper-start.sh"]
