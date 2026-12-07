#!/bin/bash
#********************************************************************************************
#
# This program is an unpublished work fully protected by the United States
# copyright laws and is considered a trade secret belonging to Sify Corp.
# To the extent that this work may be considered "published", the following notice applies
# "(C) 2026, Sify Corp"
#
# Any unauthorized use, reproduction, distribution, display, modification,
# or disclosure of this program is strictly prohibited.
#
#********************************************************************************************
#
# Build and push sify-mcp-services Docker image.
#
# Registry configuration (required — no hardcoded default):
#   1. export DOCKER_REGISTRY=your-registry:5000
#   2. export IMAGE_REGISTRY=your-registry:5000   (same as Helm install script)
#   3. cp docker/registry.env.example docker/registry.env  and edit
#
# Optional environment variables:
#   IMAGE_TAG            Image tag (default: 1.0.0)
#   PRODUCT_NAME         Image name (default: sify-mcp-services)
#   DOCKER_PUSH_DISABLED Set to any value to build only, skip push
#
# Examples:
#   DOCKER_REGISTRY=172.16.26.41:5000 ./package-sify-mcp-services.sh
#   IMAGE_TAG=1.0.1 DOCKER_REGISTRY=172.16.26.41:5000 ./package-sify-mcp-services.sh
#   DOCKER_PUSH_DISABLED=1 DOCKER_REGISTRY=172.16.26.41:5000 ./package-sify-mcp-services.sh
#
BASE_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

cd "${BASE_DIR}"
./bld-docker.sh
