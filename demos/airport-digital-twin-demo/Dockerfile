FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8765 \
    AIRPORT_IDENTITY_MODE=local-demo \
    AIRPORT_CONNECTION_AGENT_DEMO=1 \
    AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=0 \
    AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER=0

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY AGENTS.md README.md Makefile .env.example ./
COPY config ./config
COPY src ./src
COPY web ./web
COPY usd ./usd
COPY exts ./exts
COPY scripts ./scripts

RUN mkdir -p /app/results /app/usd/runtime

EXPOSE 8765

CMD ["sh", "-c", "python3 src/render_preview.py >/dev/null && python3 src/simulator.py --scenario normal >/dev/null && python3 src/simulator.py --scenario congestion >/dev/null && python3 src/simulator.py --scenario gate_closure >/dev/null && exec python3 src/omniverse_bridge.py --host 0.0.0.0 --port ${PORT:-8765}"]
