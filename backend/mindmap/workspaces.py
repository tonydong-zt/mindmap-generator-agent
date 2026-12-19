from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Lock

from sqlalchemy import select, update

from .agent import Agent
from .config import Settings
from .deepseek import DeepSeek
from .presentations import PresentationLibrary
from .store import Job, MindMap, Store, Usage


@dataclass
class Workspace:
    store: Store
    model: DeepSeek
    agent: Agent
    library: PresentationLibrary


class Workspaces:
    def __init__(self, config: Settings, model_factory):
        self.config = config
        self.model_factory = model_factory
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mindmap")
        self.presentation_pools = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="ppt-index"),
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="ppt-preview"),
        )
        self.workspaces: dict[str, Workspace] = {}
        self.lock = Lock()

    def get(self, account_id: str = "") -> Workspace:
        with self.lock:
            if account_id not in self.workspaces:
                directory = self.config.mindmap_data_dir
                if account_id:
                    directory = directory / "accounts" / account_id
                store = Store(directory)
                model = self.model_factory(store, self.config)
                try:
                    library = PresentationLibrary(store, self.config, self.presentation_pools)
                    with store.session.begin() as session:
                        pending = session.scalars(select(Job).where(Job.status.in_(["queued", "running"])))
                        for job in pending:
                            saved = session.scalars(select(MindMap.id).where(MindMap.job_id == job.id).order_by(MindMap.created_at))
                            job.map_ids = list(saved)
                            job.status = job.stage = "interrupted"
                            job.errors = [*job.errors, {"file": job.current, "message": "服务重启导致任务中断，可重新上传"}]
                        session.execute(update(Usage).where(Usage.status == "reserved").values(status="unknown"))
                    library.backfill()
                    self.workspaces[account_id] = Workspace(store, model, Agent(store, self.config, model), library)
                except BaseException:
                    model.client.close()
                    store.engine.dispose()
                    raise
            return self.workspaces[account_id]

    def close(self) -> None:
        self.pool.shutdown(wait=True, cancel_futures=True)
        for pool in self.presentation_pools:
            pool.shutdown(wait=True, cancel_futures=True)
        for workspace in self.workspaces.values():
            workspace.model.client.close()
            workspace.store.engine.dispose()
