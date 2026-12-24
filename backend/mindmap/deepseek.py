import json
import time
from threading import Lock
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from .config import Settings, custom_key
from .store import Store, Usage

MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/chat/completions"
# Peak CNY rates in micro-yuan per token: cached 0.04, uncached 2, output 8.
INPUT_RESERVE = 1_048_576 * 2
RESERVE_LOCK = Lock()
Output = TypeVar("Output", bound=BaseModel)


class ModelError(Exception):
    pass


class ModelOutputError(ModelError):
    def __init__(self, message: str, *, feedback: str | None = None, truncated: bool = False):
        super().__init__(message)
        self.feedback = feedback or message
        self.truncated = truncated


class DeepSeek:
    def __init__(self, store: Store, config: Settings):
        self.store = store
        self.config = config
        self.client = httpx.Client(timeout=httpx.Timeout(100, connect=12))

    @property
    def configured(self) -> bool:
        return bool(self._key())

    def _key(self) -> str:
        return custom_key(self.store.directory) or self.config.deepseek_api_key.get_secret_value()

    def _reserve(self, job_id: str, stage: str, max_tokens: int) -> int:
        upper = INPUT_RESERVE + max_tokens * 8
        with RESERVE_LOCK, self.store.session.begin() as session:
            spent = session.scalar(select(func.coalesce(func.sum(Usage.cost_micro), 0)))
            if spent + upper > round(self.config.mindmap_budget_yuan * 1_000_000):
                raise ModelError("DeepSeek 预算不足，请查看已有用量或核对未结算请求")
            row = Usage(job_id=job_id, stage=stage, model=MODEL, cost_micro=upper, status="reserved")
            session.add(row)
            session.flush()
            return row.id

    def _settle(self, row_id: int, usage: Any = None, *, rejected: bool = False) -> None:
        with self.store.session.begin() as session:
            row = session.get(Usage, row_id)
            if rejected:
                row.status = "rejected"
                row.cost_micro = 0
                return
            row.status = "unknown"
            if not isinstance(usage, dict):
                return
            prompt = usage.get("prompt_tokens")
            output = usage.get("completion_tokens")
            cached = usage.get("prompt_cache_hit_tokens", 0)
            if not all(type(value) is int and value >= 0 for value in (prompt, output, cached)):
                return
            if cached > prompt:
                return
            row.cached = cached
            row.uncached = prompt - cached
            row.output = output
            row.cost_micro = (cached + 24) // 25 + (prompt - cached) * 2 + output * 8
            row.status = "settled"

    def request(self, job_id: str, stage: str, prompt: str, data: dict, contract: type[Output],
                max_tokens: int) -> Output:
        token = self._key()
        if not token:
            raise ModelError("请在 API 设置中添加 DeepSeek API Key")
        body = {
            "model": MODEL, "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
            ],
            "max_tokens": max_tokens,
        }
        for attempt in range(2):
            row_id = self._reserve(job_id, stage, max_tokens)
            try:
                response = self.client.post(ENDPOINT, json=body, headers={"Authorization": "Bearer " + token})
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                self._settle(row_id, rejected=True)
                if attempt == 0:
                    time.sleep(1)
                    continue
                raise ModelError("无法连接 DeepSeek，请检查网络") from error
            except httpx.HTTPError as error:
                self._settle(row_id)
                raise ModelError("DeepSeek 请求中断，保留本次预算预留") from error

            if response.status_code == 429 and attempt == 0:
                self._settle(row_id, rejected=True)
                time.sleep(1)
                continue
            if response.is_error:
                self._settle(row_id, rejected=response.status_code < 500)
                if response.status_code in {401, 403}:
                    raise ModelError("DeepSeek 拒绝了此 API Key，请在 API 设置中检查或更换")
                raise ModelError(f"DeepSeek 调用失败（HTTP {response.status_code}）")
            try:
                result = response.json()
            except ValueError as error:
                self._settle(row_id)
                raise ModelError("DeepSeek 返回无法解析的响应") from error
            self._settle(row_id, result.get("usage") if isinstance(result, dict) else None)
            try:
                choice = result["choices"][0]
                if choice["finish_reason"] == "length":
                    message = "DeepSeek 的回答超过输出限制" if stage == "chat" else "DeepSeek 返回的知识结构超过输出限制"
                    raise ModelOutputError(message, truncated=True)
                content = choice["message"]["content"]
                if content is None or isinstance(content, str) and not content.strip():
                    raise ModelOutputError(f"DeepSeek 在 {stage} 阶段返回了空内容",
                                           feedback="The previous response was empty. Return the full JSON object.")
                return contract.model_validate_json(content)
            except ValidationError as error:
                problems = error.errors(include_url=False, include_context=False, include_input=False)
                feedback = "; ".join(
                    problem["type"] if problem["type"] == "extra_forbidden" else
                    f"{'.'.join(map(str, problem['loc'])) or 'root'}: {problem['type']}"
                    for problem in problems[:8]
                )
                reason = "JSON 语法错误" if problems[0]["type"] == "json_invalid" else "JSON 字段校验失败"
                raise ModelOutputError(f"DeepSeek 在 {stage} 阶段出现{reason}",
                                       feedback=feedback) from error
            except (KeyError, IndexError, TypeError) as error:
                raise ModelOutputError(f"DeepSeek 在 {stage} 阶段返回的响应缺少必要字段") from error
        raise ModelError("DeepSeek 暂时不可用")

