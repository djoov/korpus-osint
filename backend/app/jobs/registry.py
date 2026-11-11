"""Maps job kinds to handlers. Milestones 2B and 2C register `fetch_source` and
`parse_document`; until then queued jobs fail with `no_handler`."""

from collections.abc import Mapping

from app.jobs.worker import JobHandler


def build_handlers() -> Mapping[str, JobHandler]:
    return {}
