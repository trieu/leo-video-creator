from __future__ import annotations

from contextlib import contextmanager

import dagster as dg

from video_pipeline.runtime import open_service


class VideoServiceResource(dg.ConfigurableResource):
    @contextmanager
    def open(self):
        with open_service(require_persistent=True) as service:
            yield service
