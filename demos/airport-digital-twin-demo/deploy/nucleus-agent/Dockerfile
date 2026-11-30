ARG OMNIVERSE_KIT_BASE_IMAGE
FROM ${OMNIVERSE_KIT_BASE_IMAGE}
WORKDIR /opt/airport-agent
COPY scripts/publish_nucleus_staging.py ./publish_nucleus_staging.py
COPY scripts/run_connection_agent.py ./run_connection_agent.py
COPY src/connection_agent.py src/connection_jobs.py src/config_generator.py ./src/
ENTRYPOINT ["python3", "/opt/airport-agent/publish_nucleus_staging.py"]
