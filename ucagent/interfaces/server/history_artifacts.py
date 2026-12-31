"""Immutable accepted-artifact lookup shared by the history endpoints."""

from fastapi import HTTPException


def accepted_files(evidence, task_id, client_id, row):
    """Match the selected actor's exact digest to the immutable acceptance receipt."""
    sources = {}
    for name, recorded in row.get("artifacts", {}).items():
        try:
            source, receipt = evidence.artifact(task_id, client_id, name)
        except (FileNotFoundError, ValueError) as error:
            raise HTTPException(404, "Accepted artifact unavailable") from error
        digest = recorded if row.get("sub_id") else recorded["sha256"]
        if digest != receipt["sha256"]:
            raise HTTPException(409, "Artifact differs from the selected execution")
        sources[name] = source
    return sources
