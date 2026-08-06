"""ORM loading safeguards for the production repository catalog."""

from sqlalchemy import inspect

from app.models.repository import Repository


def test_repository_collections_are_not_eagerly_loaded():
    mapper = inspect(Repository)

    for relationship_name in ("code_chunks", "questions", "analysis_jobs"):
        relationship = mapper.relationships[relationship_name]
        assert relationship.lazy == "raise"
        assert relationship.passive_deletes is True
