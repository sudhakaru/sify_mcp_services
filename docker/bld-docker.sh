#!/bin/bash
#********************************************************************************************
# This program is an unpublished work fully protected by the United States
# copyright laws and is considered a trade secret belonging to Sify Corp.
# To the extent that this work may be considered "published", the following notice applies
# "(C) 2026, Sify Corp."
#
# Any unauthorized use, reproduction, distribution, display, modification,
# or disclosure of this program is strictly prohibited.
#
#********************************************************************************************

set -euo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
REPO_ROOT="$( cd "$SCRIPT_DIR/.." && pwd )"

PRODUCT_NAME="${PRODUCT_NAME:-sify-mcp-services}"
IMAGE_TAG="${IMAGE_TAG:-1.0.0}"

# Registry: registry.env overrides registry.env.example (gitignored vs committed template)
if [[ -f "${SCRIPT_DIR}/registry.env" ]]; then
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/registry.env"
elif [[ -f "${SCRIPT_DIR}/registry.env.example" ]]; then
    echo "Note: using ${SCRIPT_DIR}/registry.env.example (copy to registry.env to customize)"
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/registry.env.example"
fi

# Accept either name; IMAGE_REGISTRY matches the Helm install script variable.
DOCKER_REGISTRY="${DOCKER_REGISTRY:-${IMAGE_REGISTRY:-}}"

if [[ -z "${DOCKER_REGISTRY}" ]]; then
    echo "Error: Docker registry is not configured." >&2
    echo "" >&2
    echo "Set DOCKER_REGISTRY or IMAGE_REGISTRY, for example:" >&2
    echo "  DOCKER_REGISTRY=172.16.26.41:5000 ./bld-docker.sh" >&2
    echo "" >&2
    echo "Or copy and edit the local registry config:" >&2
    echo "  cp docker/registry.env.example docker/registry.env" >&2
    exit 1
fi

DOCKER_REGISTRY="${DOCKER_REGISTRY%/}"

src_image_tag="${PRODUCT_NAME}:${IMAGE_TAG}"
target_repo="${DOCKER_REGISTRY}/${PRODUCT_NAME}:${IMAGE_TAG}"

if ! command -v docker >/dev/null 2>&1; then
    echo "docker command not found" >&2
    exit 1
fi

echo -e "\nBuilding image: ${src_image_tag}"
echo "Target registry: ${target_repo}\n"

mkdir -p tmp/scripts
cp -r "${REPO_ROOT}/com" tmp/
cp "${REPO_ROOT}/requirements.txt" tmp/
cp "${REPO_ROOT}/com/sify/templates/optimized_templates.json" tmp/
cp "${REPO_ROOT}/com/sify/templates/flt_template.json" tmp/
cp "${REPO_ROOT}/com/sify/templates/worknote_templates.json" tmp/
cp "${REPO_ROOT}/scripts/start_mcp_server.sh" tmp/scripts/
cp "${REPO_ROOT}/scripts/stop_mcp_server.sh" tmp/scripts/

docker build -t "${src_image_tag}" -f "${SCRIPT_DIR}/Dockerfile" "${SCRIPT_DIR}"
build_status=$?

rm -rf tmp

if [[ $build_status != 0 ]]; then
    echo "****** Docker build failed for ${src_image_tag} ******" >&2
    exit 1
fi

if [[ -n ${DOCKER_PUSH_DISABLED:-} ]]; then
    echo "****** Skipping push (DOCKER_PUSH_DISABLED is set) ******"
    exit 0
fi

echo -e "\nPushing image to ${target_repo}\n"
docker tag "${src_image_tag}" "${target_repo}"
docker push "${target_repo}"
if [[ $? == 0 ]]; then
    echo "****** Successfully pushed ${src_image_tag} to ${target_repo} ******"
    docker image rm "${target_repo}" >/dev/null 2>&1
else
    echo "****** Failed to push ${src_image_tag} to ${target_repo} ******" >&2
    exit 1
fi
