import json
import re
import subprocess
import tomllib
from dataclasses import fields
from importlib import resources
from pathlib import Path

from packaging.requirements import Requirement

import leo_video_creator
from leo_video_pipeline.config import _ENV_NAMES, Settings


def test_distribution_name_and_console_entry_points():
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")

    assert re.search(r'^name = "leo-video-creator"$', text, re.MULTILINE)
    assert re.search(r'^version = "[^"]+"$', text, re.MULTILINE)
    assert 'requires-python = ">=3.12,<=3.14"' in text
    assert 'leo-video-creator = "leo_video_pipeline.cli:main"' in text
    assert 'leo-create-video = "leo_video_pipeline.cli:main"' in text
    assert '"Programming Language :: Python :: 3.12"' in text
    assert '"Programming Language :: Python :: 3.13"' in text
    assert '"Programming Language :: Python :: 3.14"' in text


def _requirements(path: Path) -> dict[str, str]:
    requirements = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        requirement = line.strip()
        if not requirement or requirement.startswith(("#", "-r ")):
            continue
        parsed = Requirement(requirement)
        requirements[parsed.name.casefold()] = str(parsed)
    return requirements


def test_pyproject_dependencies_match_requirements_files():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    expected = _requirements(root / "requirements.txt")
    actual = {
        parsed.name.casefold(): str(parsed)
        for parsed in map(Requirement, project["dependencies"])
    }
    assert actual == expected

    assert {
        parsed.name.casefold(): str(parsed)
        for parsed in map(Requirement, project["optional-dependencies"]["dev"])
    } == _requirements(root / "requirements-dev.txt")
    app_dependencies = {
        parsed.name.casefold(): str(parsed)
        for parsed in map(Requirement, project["optional-dependencies"]["app"])
    }
    assert app_dependencies == {
        "fastapi": "fastapi>=0.168.3",
        "uvicorn": "uvicorn",
    }


def test_alias_package_exposes_public_api():
    assert leo_video_creator.__version__
    assert leo_video_creator.Settings is not None
    assert leo_video_creator.JobSpec is not None
    assert leo_video_creator.SourceMetadata is not None
    assert leo_video_creator.VideoService is not None
    assert leo_video_creator.VideoCreator is not None
    assert leo_video_creator.VideoJobRequest is not None
    assert leo_video_creator.open_service is not None
    assert leo_video_creator.open_creator is not None
    assert (Path(leo_video_creator.__file__).parent / "py.typed").is_file()


def test_readme_and_cli_use_leo_identity():
    root = Path(__file__).resolve().parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    cli = (root / "leo_video_pipeline/cli.py").read_text(encoding="utf-8")

    assert readme.startswith("# LEO Video Creator")
    assert "LEO Video Creator" in cli
    assert "python -m pip install --upgrade leo-video-creator" in readme
    assert "each limited to 20 words" not in readme
    assert "Highest-ranked answer" not in readme
    assert "containing only the strongest supported insight" not in readme


def test_sample_notebooks_use_current_creator_lifecycle():
    root = Path(__file__).resolve().parents[1]
    notebook_paths = (
        root / "sample/leo_video_creator_local.ipynb",
        root / "sample/leo_video_creator-demo.ipynb",
    )

    for path in notebook_paths:
        notebook = json.loads(path.read_text(encoding="utf-8"))
        source = "\n".join(
            "".join(cell.get("source", []))
            for cell in notebook["cells"]
            if cell.get("cell_type") == "code"
        )

        assert "from leo_video_creator import VideoCreator" in source
        assert "with VideoCreator.open(" in source
        assert "creator.run(request, output=OUTPUT_PATH)" in source
        assert "generate_metadata_from_url(" in source
        assert '"total_generated_images": 3' in source
        assert "total_generated_images=metadata.total_generated_images" in source
        assert "generation_settings=settings" in source
        assert "IMAGE_SOURCE_URL" in source
        assert "COVER_IMAGE_PATH = URL_INPUT_DIR / \"cover.jpg\"" in source
        assert source.index("timed_step(\"Download source image\")") < source.index(
            "timed_step(\"Generate metadata from URL\")"
        )
        assert "--generate-metadata-from-url" not in source
        assert "open_creator" not in source
        assert "creator.submit(" not in source
        assert "creator.deliver(" not in source
        assert '"STORAGE_BACKEND"' not in source
        assert '"SQLITE_PATH"' not in source
        assert '"ARTIFACT_DIR"' not in source


def test_implementation_package_uses_leo_name():
    root = Path(__file__).resolve().parents[1]

    assert (root / "leo_video_pipeline/__init__.py").is_file()
    assert (root / "leo_video_pipeline/py.typed").is_file()
    assert not (root / "video_pipeline").exists()


def test_shell_scripts_are_grouped_in_shell_directory():
    root = Path(__file__).resolve().parents[1]
    scripts = {
        "build.sh",
        "clean-video-caches.sh",
        "create-video.sh",
        "setup-dev.sh",
        "tests.sh",
    }

    assert all((root / "shell" / name).is_file() for name in scripts)
    assert all((root / "shell" / name).stat().st_mode & 0o111 for name in scripts)
    assert all(not (root / name).exists() for name in scripts)


def test_main_entry_point_is_consolidated_in_public_package():
    root = Path(__file__).resolve().parents[1]

    assert not (root / "main.py").exists()
    assert (root / "leo_video_creator/__main__.py").is_file()

    create_script = (root / "shell/create-video.sh").read_text(encoding="utf-8")
    assert ".venv/bin/python -m leo_video_creator" in create_script


def test_shell_scripts_pass_bash_syntax_check():
    root = Path(__file__).resolve().parents[1]

    for script in sorted((root / "shell").glob("*.sh")):
        subprocess.run(
            ["bash", "-n", str(script)],
            check=True,
            cwd=root,
            capture_output=True,
            text=True,
        )


def test_build_script_resolves_repository_from_another_working_directory(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [str(root / "shell/build.sh"), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "Usage: ./shell/build.sh [--upload]" in result.stdout


def test_test_script_runs_pytest_in_parallel():
    root = Path(__file__).resolve().parents[1]
    script = (root / "shell/tests.sh").read_text(encoding="utf-8")

    assert 'import xdist' in script
    assert '-n "$PYTEST_WORKERS"' in script
    assert "--dist load" in script


def test_packaged_source_metadata_resource_is_valid():
    from leo_video_pipeline.jobs import load_default_json_object

    values = load_default_json_object()
    assert values["author"]
    assert values["email"]
    assert values["website"]


def test_packaged_ai_prompt_templates_are_available():
    package = resources.files("leo_video_pipeline.ai_prompts")
    expected = {
        "content.txt",
        "content_verification.txt",
        "key_takeaways.txt",
        "narration.txt",
        "summary_runtime_repair.txt",
        "summary_scenes.txt",
        "vision.txt",
        "visual_plan.txt",
    }

    assert expected <= {
        item.name
        for item in package.iterdir()
        if item.is_file()
    }
    assert package.joinpath("vision.txt").read_text(encoding="utf-8").startswith(
        "Analyze the attached images"
    )


def test_real_quick_start_sample_is_complete():
    root = Path(__file__).resolve().parents[1]
    sample_dir = root / "sample/input1"
    metadata = sample_dir / "source-metadata.json"

    assert metadata.is_file()
    supported = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".avif"}
    assert any(path.is_file() and path.suffix.lower() in supported
               for path in sample_dir.rglob("*"))


def test_environment_example_is_parseable_and_has_no_duplicate_keys():
    from dotenv import dotenv_values

    from leo_video_pipeline.jobs import PIPELINE_VERSION

    root = Path(__file__).resolve().parents[1]
    path = root / ".env.example"
    text = path.read_text(encoding="utf-8")

    keys = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        keys.append(line.split("=", 1)[0].strip())

    assert len(keys) == len(set(keys))

    values = dotenv_values(path)
    assert values["STORAGE_BACKEND"] == "sqlite"
    assert values["SQLITE_PATH"] == ".video_store/state.sqlite3"
    assert values["ARTIFACT_DIR"] == ".video_store"
    assert values["DATABASE_URL"].startswith("postgresql://")
    assert values["SUBTITLE_FONT"] == "DejaVu Sans"
    assert values["PIPELINE_VERSION"] == PIPELINE_VERSION


def test_pipeline_version_environment_precedence(tmp_path):
    from leo_video_pipeline.jobs import load_pipeline_version

    (tmp_path / ".env").write_text("PIPELINE_VERSION=33\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("PIPELINE_VERSION=38\n", encoding="utf-8")

    assert load_pipeline_version({"PIPELINE_VERSION": "36"}, tmp_path) == "36"
    assert load_pipeline_version({}, tmp_path) == "33"
    (tmp_path / ".env").unlink()
    assert load_pipeline_version({}, tmp_path) == "38"


def test_environment_example_covers_settings_without_runtime_config_drift():
    from dotenv import dotenv_values

    root = Path(__file__).resolve().parents[1]
    values = dotenv_values(root / ".env.example")
    settings = Settings.from_env(values)
    setting_env_names = {
        _ENV_NAMES.get(field.name, field.name.upper()): field.name
        for field in fields(Settings)
    }
    runtime_keys = {
        "STORAGE_BACKEND",
        "SQLITE_PATH",
        "ARTIFACT_DIR",
        "DATABASE_URL",
        "POSTGIS_VERSION",
        "POSTGRES_HOST_BIND",
        "POSTGRES_HOST_PORT",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "PUBLISHING_STORAGE_BACKEND",
        "PUBLISHING_SQLITE_PATH",
        "PUBLISHING_DATABASE_URL",
        "PUBLISHING_CHECKPOINT_PATH",
        "PUBLISHING_ARTIFACT_DIR",
        "PUBLISHING_MATERIALIZATION_ROOT",
        "PUBLISHING_CREDENTIAL_PREFIX",
        "PUBLISHING_YOUTUBE_PRIMARY_ACCESS_TOKEN",
        "PUBLISHING_YOUTUBE_PRIMARY_REFRESH_TOKEN",
        "PUBLISHING_YOUTUBE_PRIMARY_CLIENT_ID",
        "PUBLISHING_YOUTUBE_PRIMARY_CLIENT_SECRET",
        "PUBLISHING_YOUTUBE_PRIMARY_TOKEN_URI",
        "PUBLISHING_YOUTUBE_PRIMARY_EXPIRES_AT",
        "PIPELINE_VERSION",
        "LOG_LEVEL",
    }

    assert set(values) - set(setting_env_names) == runtime_keys
    assert set(setting_env_names) - set(values) == {"GEMINI_MODEL"}
    assert Settings().openrouter_model == "~deepseek/deepseek-flash-latest"
    assert Settings().openrouter_tts_model == "qwen/qwen-audio-3.1-tts-flash"
    assert settings.tts_concurrency == 2
    assert settings.render_workers == 8
    assert settings.render_cpu_threads == 6
