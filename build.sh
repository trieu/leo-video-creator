#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

usage() {
    cat <<'EOF'
Usage: ./build.sh [--upload]

Build the source and wheel distributions. When --upload is supplied, validate
and publish the distributions in dist/ to PyPI with Twine.
EOF
}

UPLOAD=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --upload)
            UPLOAD=true
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "ERROR: Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

require_python_311() {
    local python="$1"
    if [[ ! -x "$python" ]] && ! command -v "$python" >/dev/null 2>&1; then
        return 1
    fi
    "$python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

if [[ -n "${PYTHON:-}" ]] && require_python_311 "$PYTHON"; then
    :
elif [[ -n "${PYTHON:-}" ]]; then
    echo "ERROR: PYTHON must run Python 3.11 or newer: $PYTHON" >&2
    exit 1
elif command -v python3.12 >/dev/null 2>&1 && require_python_311 python3.12; then
    PYTHON="python3.12"
elif command -v python3.11 >/dev/null 2>&1 && require_python_311 python3.11; then
    PYTHON="python3.11"
else
    echo "ERROR: Python 3.11 or newer is required" >&2
    exit 1
fi

if ! "$PYTHON" -c "import build" >/dev/null 2>&1; then
    if ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
        "$PYTHON" -m ensurepip --upgrade
    fi
    "$PYTHON" -m pip install --disable-pip-version-check build
fi

rm -rf "$ROOT_DIR/build"
rm -rf "$ROOT_DIR/dist"
mkdir -p dist
"$PYTHON" -m build --sdist --wheel --outdir dist

echo "Built LEO Video Creator packages:"
find dist -maxdepth 1 -type f -printf '  %f\n' | sort

if [[ "$UPLOAD" == true ]]; then
    if ! "$PYTHON" -c "import twine" >/dev/null 2>&1; then
        if ! "$PYTHON" -m pip --version >/dev/null 2>&1; then
            "$PYTHON" -m ensurepip --upgrade
        fi
        "$PYTHON" -m pip install --disable-pip-version-check twine
    fi

    DIST_ARTIFACT_LIST="$(
        "$PYTHON" - <<'PY'
from email.parser import BytesParser
from pathlib import Path
import tarfile
import tomllib
import zipfile

project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
expected_name = project["name"].lower().replace("_", "-")
expected_version = project["version"]
artifacts = sorted(Path("dist").iterdir())

if len(artifacts) != 2:
    raise SystemExit(
        f"Expected exactly one wheel and one source archive, found {len(artifacts)} artifacts"
    )

for artifact in artifacts:
    if artifact.suffix == ".whl":
        with zipfile.ZipFile(artifact) as archive:
            metadata_paths = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            if len(metadata_paths) != 1:
                raise SystemExit(f"{artifact}: expected exactly one METADATA file")
            metadata = BytesParser().parsebytes(archive.read(metadata_paths[0]))
    elif artifact.name.endswith(".tar.gz"):
        with tarfile.open(artifact, "r:gz") as archive:
            metadata_members = [
                member
                for member in archive.getmembers()
                if member.name.count("/") == 1 and member.name.endswith("/PKG-INFO")
            ]
            if len(metadata_members) != 1:
                raise SystemExit(f"{artifact}: expected exactly one top-level PKG-INFO file")
            extracted = archive.extractfile(metadata_members[0])
            if extracted is None:
                raise SystemExit(f"{artifact}: could not read PKG-INFO")
            metadata = BytesParser().parse(extracted)
    else:
        raise SystemExit(f"{artifact}: unexpected distribution format")

    actual_name = metadata["Name"].lower().replace("_", "-")
    actual_version = metadata["Version"]
    if actual_name != expected_name or actual_version != expected_version:
        raise SystemExit(
            f"{artifact}: built metadata {actual_name} {actual_version!r} does not match "
            f"{expected_name} {expected_version!r}"
        )

    print(artifact)
PY
    )"
    mapfile -t DIST_ARTIFACTS <<<"$DIST_ARTIFACT_LIST"

    if [[ "${#DIST_ARTIFACTS[@]}" -ne 2 ]]; then
        echo "ERROR: Upload aborted because the built artifact set is invalid" >&2
        exit 1
    fi

    "$PYTHON" -m twine check "${DIST_ARTIFACTS[@]}"
    "$PYTHON" -m twine upload "${DIST_ARTIFACTS[@]}"
fi
