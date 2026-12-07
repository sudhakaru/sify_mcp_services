FROM python:3.11-slim

# Labels
LABEL org.opencontainers.image.title="sify-mcp-services"
LABEL org.opencontainers.image.description="Sify MCP Services for ServiceNow journal entry processing"
LABEL org.opencontainers.image.version="1.0.1"

# Create non-root user for security
RUN groupadd --gid 1000 appgroup && \
    useradd --uid 1000 --gid appgroup --shell /bin/bash --create-home appuser

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    net-tools \
    procps \
    tini \
    lsof \
    vim \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

WORKDIR /app

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Install Python dependencies
COPY tmp/requirements.txt /app/
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy Python package
COPY tmp/com /app/com

# Copy shell scripts
COPY tmp/scripts/*.sh /app/bin/

# Create necessary directories
RUN mkdir -p /app/logs /app/data /app/templates

COPY tmp/optimized_templates.json /app/templates/optimized_templates.json
COPY tmp/flt_template.json /app/templates/flt_template.json
COPY tmp/worknote_templates.json /app/templates/worknote_templates.json

# Make scripts executable
RUN find /app -type f -name "*.sh" -exec chmod +x {} \;

# Set ownership
RUN chown -R appuser:appgroup /app

# Switch to non-root user
USER appuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    MCP_SERVER_HOST=0.0.0.0 \
    MCP_SERVER_PORT=8050 \
    LOG_LEVEL=debug

# Health check with more lenient timing
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=5 \
    CMD curl -f http://${MCP_SERVER_HOST:-0.0.0.0}:${MCP_SERVER_PORT:-8050}/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/bin/start_mcp_server.sh"]
