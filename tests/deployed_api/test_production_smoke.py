from __future__ import annotations

import time
from pathlib import Path
from typing import Dict

import httpx
import pytest

from diffio import DiffioApiError, DiffioClient

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"
SAMPLE_AUDIO = FIXTURES_DIR / "sample-audio.mp3"


def _wait_for_generation_complete(
    client: DiffioClient,
    *,
    generation_id: str,
    api_project_id: str,
    timeout_seconds: float,
    poll_seconds: float,
):
    deadline = time.monotonic() + timeout_seconds
    last_progress = None

    while time.monotonic() < deadline:
        progress = client.generations.get_progress(
            generationId=generation_id,
            apiProjectId=api_project_id,
        )
        last_progress = progress

        if progress.status == "complete":
            return progress

        if progress.status in {"failed", "error"}:
            raise AssertionError(
                "Generation failed"
                f" (preProcessing={progress.preProcessing.status},"
                f" inference={progress.inference.status},"
                f" error={progress.error}, details={progress.errorDetails})"
            )

        time.sleep(poll_seconds)

    raise AssertionError(
        "Timed out waiting for generation completion"
        f" (lastStatus={getattr(last_progress, 'status', None)})"
    )


def _wait_for_download(
    client: DiffioClient,
    *,
    generation_id: str,
    api_project_id: str,
    timeout_seconds: float,
    poll_seconds: float,
):
    deadline = time.monotonic() + timeout_seconds
    last_error = None

    while time.monotonic() < deadline:
        try:
            return client.generations.get_download(
                generationId=generation_id,
                apiProjectId=api_project_id,
                downloadType="audio",
            )
        except DiffioApiError as exc:
            if exc.statusCode in {404, 409}:
                last_error = exc
                time.sleep(poll_seconds)
                continue
            raise

    detail = f" (lastStatus={last_error.statusCode})" if last_error else ""
    raise AssertionError(f"Timed out waiting for download{detail}")


@pytest.fixture(scope="module")
def smoke_run(
    deployed_api_key: str,
    deployed_base_url: str,
    smoke_timeout_seconds: float,
    smoke_poll_seconds: float,
) -> Dict[str, str]:
    if not SAMPLE_AUDIO.exists():
        raise FileNotFoundError(f"Missing test audio fixture: {SAMPLE_AUDIO}")

    with DiffioClient(apiKey=deployed_api_key, baseUrl=deployed_base_url) as client:
        project = client.create_project(
            filePath=str(SAMPLE_AUDIO),
            contentType="audio/mpeg",
        )

        generation = client.create_generation(
            apiProjectId=project.apiProjectId,
            model="diffio-2-flash",
            sampling={"steps": 10},
        )

        progress = _wait_for_generation_complete(
            client,
            generation_id=generation.generationId,
            api_project_id=project.apiProjectId,
            timeout_seconds=smoke_timeout_seconds,
            poll_seconds=smoke_poll_seconds,
        )

        download = _wait_for_download(
            client,
            generation_id=generation.generationId,
            api_project_id=project.apiProjectId,
            timeout_seconds=smoke_timeout_seconds,
            poll_seconds=smoke_poll_seconds,
        )

        download_response = httpx.get(download.downloadUrl, timeout=30.0)
        if download_response.status_code != 200:
            raise AssertionError(
                f"Download request failed: {download_response.status_code} {download_response.text}"
            )
        if not download_response.content:
            raise AssertionError("Download returned empty content")

        return {
            "apiProjectId": project.apiProjectId,
            "uploadMethod": project.uploadMethod,
            "uploadUrl": project.uploadUrl,
            "objectPath": project.objectPath,
            "bucket": project.bucket,
            "expiresAt": project.expiresAt,
            "generationId": generation.generationId,
            "generationModelKey": generation.modelKey,
            "generationStatus": generation.status,
            "progressStatus": progress.status,
            "downloadType": download.downloadType,
            "downloadMimeType": download.mimeType,
            "downloadUrl": download.downloadUrl,
        }


@pytest.mark.deployed_smoke
def test_create_project_and_list_visibility(
    deployed_api_key: str,
    deployed_base_url: str,
    smoke_run: Dict[str, str],
) -> None:
    assert smoke_run["apiProjectId"]
    assert smoke_run["uploadUrl"].startswith("http")
    assert smoke_run["uploadMethod"] in {"PUT", "POST"}
    assert smoke_run["objectPath"]
    assert smoke_run["bucket"]
    assert smoke_run["expiresAt"]

    with DiffioClient(apiKey=deployed_api_key, baseUrl=deployed_base_url) as client:
        projects = client.projects.list()
    project_ids = {project.apiProjectId for project in projects.projects}
    assert smoke_run["apiProjectId"] in project_ids


@pytest.mark.deployed_smoke
def test_generation_progress_to_download(smoke_run: Dict[str, str]) -> None:
    assert smoke_run["generationId"]
    assert smoke_run["generationModelKey"] == "diffio-2-flash"
    assert smoke_run["generationStatus"] in {"queued", "processing", "complete"}
    assert smoke_run["progressStatus"] == "complete"
    assert smoke_run["downloadType"] in {"audio", "mp3"}
    assert smoke_run["downloadUrl"].startswith("http")
    assert smoke_run["downloadMimeType"].startswith("audio/")


@pytest.mark.deployed_smoke
def test_list_project_generations_contains_created_generation(
    deployed_api_key: str,
    deployed_base_url: str,
    smoke_run: Dict[str, str],
) -> None:
    with DiffioClient(apiKey=deployed_api_key, baseUrl=deployed_base_url) as client:
        generations = client.projects.list_generations(apiProjectId=smoke_run["apiProjectId"])

    generation_ids = {generation.generationId for generation in generations.generations}
    assert smoke_run["generationId"] in generation_ids

    status_by_id = {generation.generationId: generation.status for generation in generations.generations}
    assert status_by_id[smoke_run["generationId"]] in {"queued", "processing", "complete"}
