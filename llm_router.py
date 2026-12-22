"""多模型分层路由、指数退避重试、主备降级与费用硬熔断网关（纯 OpenAI 兼容协议）。"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import time
from typing import Callable

from openai import OpenAI

from tracer import RunTracer

DEFAULT_FAST_MODEL = os.environ.get("FAST_MODEL", "deepseek-flash")
DEFAULT_STRONG_MODEL = os.environ.get("STRONG_MODEL", "deepseek-v4-pro")
DEFAULT_MODELS_CONFIG = Path.home() / ".my_coding_agent" / "models.json"

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class BudgetExceededError(RuntimeError):
    """单次任务累计费用触发硬上限时抛出，用于立即安全中止循环。"""

    def __init__(self, current_cost_cny: float, max_cost_cny: float) -> None:
        self.current_cost_cny = current_cost_cny
        self.max_cost_cny = max_cost_cny
        super().__init__(
            f"已触及单任务费用硬上限（当前约 ¥{current_cost_cny:.4f} >= 上限 ¥{max_cost_cny:.4f}），已安全中止。"
        )


@dataclass(frozen=True)
class ProviderSpec:
    """单个模型提供方的 OpenAI 兼容连接规格。"""

    name: str
    base_url: str
    api_key_env: str


DEFAULT_PROVIDERS: dict[str, ProviderSpec] = {
    "deepseek": ProviderSpec(
        name="deepseek",
        base_url=DEEPSEEK_BASE_URL,
        api_key_env="DEEPSEEK_API_KEY",
    ),
    "gemini": ProviderSpec(
        name="gemini",
        base_url=GEMINI_OPENAI_BASE_URL,
        api_key_env="GEMINI_API_KEY",
    ),
}


def infer_provider_for_model(model: str) -> str:
    """按模型名前缀推断所属 Provider（默认 deepseek）。"""
    low = model.lower()
    if low.startswith("gemini"):
        return "gemini"
    return "deepseek"


def is_retryable_error(exc: Exception) -> bool:
    """判断 API 异常是否属于可重试的瞬态故障（429 限流 / 5xx / 网络超时与抖动）。"""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status in (408, 409, 429) or status >= 500
    name = type(exc).__name__.lower()
    if any(k in name for k in ("timeout", "connection", "ratelimit", "internalserver", "serviceunavailable")):
        return True
    msg = str(exc).lower()
    return any(k in msg for k in ("429", "rate limit", "timeout", "timed out", "temporarily", "502", "503", "504", "connection reset", "eof"))


class ModelRouter:
    """按角色分层选模型，提供指数退避重试、主备自动降级与费用硬熔断。"""

    def __init__(
        self,
        *,
        default_client: OpenAI | None = None,
        fast_model: str = DEFAULT_FAST_MODEL,
        strong_model: str = DEFAULT_STRONG_MODEL,
        role_routes: dict[str, list[str]] | None = None,
        max_retries: int = 2,
        base_backoff_sec: float = 1.0,
        max_cost_cny: float | None = None,
        providers: dict[str, ProviderSpec] | None = None,
        clients_by_provider: dict[str, OpenAI] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.fast_model = fast_model
        self.strong_model = strong_model
        self.max_retries = max(0, max_retries)
        self.base_backoff_sec = max(0.0, base_backoff_sec)
        self.max_cost_cny = max_cost_cny
        self.providers = dict(providers or DEFAULT_PROVIDERS)
        self._default_client = default_client
        self._clients: dict[str, OpenAI] = dict(clients_by_provider or {})
        self._sleep = sleep_fn

        # 默认 4 角色分层路由表：规划用旗舰，执行/子代理/压缩/审核用快模型
        default_routes: dict[str, list[str]] = {
            "plan": self._dedup([strong_model, fast_model]),
            "execute": self._dedup([fast_model, strong_model]),
            "subagent": [fast_model],
            "compact": [fast_model],
            "reviewer": [fast_model],
        }
        if role_routes:
            for k, v in role_routes.items():
                cleaned = self._dedup(v)
                if cleaned:
                    default_routes[k] = cleaned
        self.role_routes = default_routes

    @staticmethod
    def _dedup(models: list[str]) -> list[str]:
        out: list[str] = []
        for m in models:
            if m and m not in out:
                out.append(m)
        return out

    @classmethod
    def from_config_file(
        cls,
        config_path: Path = DEFAULT_MODELS_CONFIG,
        *,
        default_client: OpenAI | None = None,
        fast_model: str | None = None,
        strong_model: str | None = None,
        fallback_model: str | None = None,
        max_cost_cny: float | None = None,
    ) -> "ModelRouter":
        """支持从可选 ~/.my_coding_agent/models.json 加载自定义路由与端点，无文件则走默认预设。"""
        cfg_providers = dict(DEFAULT_PROVIDERS)
        cfg_routes: dict[str, list[str]] = {}
        cfg_fast = fast_model or DEFAULT_FAST_MODEL
        cfg_strong = strong_model or DEFAULT_STRONG_MODEL

        if config_path.is_file():
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            cfg_fast = fast_model or raw.get("fast_model", cfg_fast)
            cfg_strong = strong_model or raw.get("strong_model", cfg_strong)
            for pname, pinfo in (raw.get("providers") or {}).items():
                if isinstance(pinfo, dict) and pinfo.get("base_url") and pinfo.get("api_key_env"):
                    cfg_providers[pname] = ProviderSpec(
                        name=pname,
                        base_url=pinfo["base_url"],
                        api_key_env=pinfo["api_key_env"],
                    )
            for role, models in (raw.get("roles") or {}).items():
                if isinstance(models, list) and models:
                    cfg_routes[role] = [str(m) for m in models]

        router = cls(
            default_client=default_client,
            fast_model=cfg_fast,
            strong_model=cfg_strong,
            role_routes=cfg_routes or None,
            max_cost_cny=max_cost_cny,
            providers=cfg_providers,
        )
        if fallback_model:
            for role in ("plan", "execute"):
                router.role_routes[role] = cls._dedup(router.role_routes[role] + [fallback_model])
        return router

    def candidates_for_role(self, role: str, override_model: str | None = None) -> list[str]:
        """返回某角色按优先级排列的候选模型列表。"""
        base = list(self.role_routes.get(role) or [self.fast_model])
        if override_model:
            return self._dedup([override_model, *base])
        return base

    def get_client(self, model: str) -> OpenAI:
        """按模型所属 Provider 懒加载对应的 OpenAI 兼容客户端。"""
        provider_name = infer_provider_for_model(model)
        if provider_name in self._clients:
            return self._clients[provider_name]
        if provider_name == "deepseek" and self._default_client is not None:
            return self._default_client

        spec = self.providers.get(provider_name)
        if spec is None:
            if self._default_client is not None:
                return self._default_client
            raise RuntimeError(f"未配置模型 {model} 对应的 Provider: {provider_name}")

        api_key = os.environ.get(spec.api_key_env)
        if not api_key and provider_name == "deepseek":
            api_key = os.environ.get("API_KEY")
        if not api_key:
            if self._default_client is not None and provider_name == "deepseek":
                return self._default_client
            raise RuntimeError(
                f"模型 {model} 需要环境变量 {spec.api_key_env}，请先在 ~/.my_coding_agent/.env 中配置。"
            )
        base_url = os.environ.get("BASE_URL", spec.base_url) if provider_name == "deepseek" else spec.base_url
        client = OpenAI(api_key=api_key, base_url=base_url)
        self._clients[provider_name] = client
        return client

    def check_budget(self, tracer: RunTracer | None) -> None:
        """核对单次任务累计费用是否触达硬上限；超限立刻抛出 BudgetExceededError。"""
        if self.max_cost_cny is None or tracer is None:
            return
        cur = tracer.current_cost_cny
        if cur >= self.max_cost_cny:
            tracer.record_route_event(
                event_kind="budget_exceeded",
                role="budget",
                primary_model=tracer.model,
                actual_model="",
                reason=f"cost ¥{cur:.4f} >= limit ¥{self.max_cost_cny:.4f}",
            )
            raise BudgetExceededError(cur, self.max_cost_cny)

    def create_completion(
        self,
        *,
        role: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        stream: bool = False,
        override_model: str | None = None,
        tracer: RunTracer | None = None,
        quiet: bool = False,
    ) -> tuple[object, str]:
        """统一调度入口：带预算检查、指数退避重试与主备自动降级，返回 (response_or_stream, actual_model)。"""
        self.check_budget(tracer)
        candidates = self.candidates_for_role(role, override_model=override_model)
        primary_model = candidates[0]
        last_exc: Exception | None = None

        for cand_idx, model_name in enumerate(candidates):
            try:
                client = self.get_client(model_name)
            except Exception as exc:
                last_exc = exc
                if tracer is not None and cand_idx + 1 < len(candidates):
                    tracer.record_route_event(
                        event_kind="fallback",
                        role=role,
                        primary_model=primary_model,
                        actual_model=candidates[cand_idx + 1],
                        reason=f"{model_name} 客户端不可用: {exc}",
                    )
                continue

            if cand_idx > 0 and tracer is not None:
                tracer.record_route_event(
                    event_kind="fallback",
                    role=role,
                    primary_model=primary_model,
                    actual_model=model_name,
                    reason=f"主模型 {primary_model} 失败，已降级到 {model_name}: {last_exc}",
                )
                if not quiet:
                    print(f"[路由降级] {role}: {primary_model} -> {model_name}")

            for attempt in range(1, self.max_retries + 2):
                try:
                    kwargs: dict = {
                        "model": model_name,
                        "messages": messages,
                    }
                    if tools is not None:
                        kwargs["tools"] = tools
                    if stream:
                        kwargs["stream"] = True
                        kwargs["stream_options"] = {"include_usage": True}
                    resp = client.chat.completions.create(**kwargs)
                    return resp, model_name
                except Exception as exc:
                    last_exc = exc
                    retryable = is_retryable_error(exc)
                    if retryable and attempt <= self.max_retries:
                        delay = self.base_backoff_sec * (2 ** (attempt - 1))
                        if tracer is not None:
                            tracer.record_route_event(
                                event_kind="retry",
                                role=role,
                                primary_model=primary_model,
                                actual_model=model_name,
                                attempt=attempt,
                                reason=f"{type(exc).__name__}: {exc}",
                            )
                        if not quiet:
                            print(f"[重试] {model_name} 第 {attempt} 次失败，{delay:.1f}s 后重试...")
                        if delay > 0:
                            self._sleep(delay)
                        continue
                    # 不可重试或本模型重试耗尽 -> 尝试下一个备选模型
                    break

        assert last_exc is not None
        raise last_exc
