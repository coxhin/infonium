from pathlib import Path
from typing import Annotated

import httpx
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    SecretStr,
)
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from infonium.document import WEB_SCHEMES
from infonium.language_model import ReasoningEffort, WireApi
from infonium.languages import language_by_name_or_tag
from infonium.pagepass import WebOrigin, web_origin
from infonium.plugin_manifest import ClientId, ClientName, PluginScope

# Only advertise known, distinct levels. Compatible services can supply their own list.
# https://docs.bigmodel.cn/cn/guide/capabilities/thinking
# https://developers.openai.com/api/docs/guides/deployment-checklist
GLM_THREE_LEVEL_MODELS = {"glm-5.3", "glm-5.3-flash", "glm-5.3-flashx", "glm-5.4"}
GLM_ALIASES: dict[ReasoningEffort, ReasoningEffort] = {
    "none": "low",
    "minimal": "low",
    "medium": "high",
    "xhigh": "max",
}

NO_INSTANCE = "no_rsshub_instance"
NOT_AN_INSTANCE = (
    "{given!r} is not the address of an RSSHub instance: give a web address that begins with"
    " http:// or https:// and names the instance's host, as http://127.0.0.1:1200"
)


def instance_address(given: str) -> str:
    # The address of the RSSHub instance, which every poll of a feed holds, a feed's as well as
    # a route's: the service does not start with one that is no web address naming its host.
    try:
        host = httpx.URL(given).host
    except httpx.InvalidURL:
        host = ""
    if not host or not given.casefold().startswith(WEB_SCHEMES):
        raise PydanticCustomError(NO_INSTANCE, NOT_AN_INSTANCE.format(given=given))
    return given


def wayback_proxy_address(given: str | None) -> str | None:
    if not given:
        return None
    origin = web_origin(given)
    # An origin can have the right shape but still name an invalid IP address.
    # Catch it at startup, before the first reader tries to verify a capture.
    try:
        httpx.URL(origin)
    except httpx.InvalidURL as error:
        raise ValueError("Invalid Wayback proxy address") from error
    return origin


class PluginClient(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ClientName
    scopes: Annotated[frozenset[PluginScope], Field(min_length=1)]
    secret_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INFONIUM_")

    data_dir: Path = Path("data")
    # The origin of the host that serves the web pages items were read from, as a frame of the
    # reader shows them, and nothing else, as https://orig.example.com; none, the app's own host
    # serves them. The reader's browser must reach it as it reaches the app. The UI's build reads
    # the same setting (web/vite.config.ts), to let the app's frames show pages from there.
    page_origin: WebOrigin | None = None
    # Whether infonium serves several people, each signed in to an account of their own: off,
    # it serves one person without signing in, and every request is the owner local's.
    accounts: bool = False
    plugin_clients: dict[ClientId, PluginClient] = {}
    # Connector overview attempts per owner and UTC day. Reading a saved digest costs none.
    plugin_digests_per_day: NonNegativeInt = 24
    model: str = "gpt-6.1-terra"
    wire_api: WireApi = WireApi.CHAT_COMPLETIONS
    # The reading language of an owner who has not chosen one, by its name or its tag; the
    # service does not start with a language it does not offer.
    language: Annotated[str, AfterValidator(language_by_name_or_tag)] = "简体中文"
    # The model a document is translated with unless the reader chooses another. For a
    # translation, and for digests and answers, the reader may choose it, the model that
    # writes digests, or one of GLM's models, which are reached at GLM's endpoint with GLM's
    # key and asked to reason as much as is set for each, by name.
    translation_model: str = "gpt-6-luna"
    glm_models: list[str] = ["glm-5.3", "glm-5.3-flash"]
    glm_base_url: str = "https://open.bigmodel.cn/api/coding/paas/v4"
    glm_api_key: SecretStr | None = None
    glm_reasoning_efforts: dict[str, ReasoningEffort] = {
        "glm-5.3": "low",
        "glm-5.3-flash": "medium",
    }
    # A relay can serve a model under another name, or accept fewer levels.
    chat_reasoning_efforts: dict[str, list[ReasoningEffort]] = {}
    # The most requests sent to GLM's endpoint in a minute, of all its models together: its
    # limit is the account's. At 8, about 4 requests of glm-5.3-flash, which take about 28 s
    # each, are under way at once; 8 at once were refused (code 1302) on 2026-11-25.
    glm_requests_per_minute: PositiveInt = 8
    figure_languages: str = "eng"
    pdf_engine: Path = Path("mineru")
    browser: Path = Path("google-chrome")
    wayback_proxy: Annotated[str | None, AfterValidator(wayback_proxy_address)] = None
    speech_base_url: str = "http://127.0.0.1:8750/v1"
    speech_api_key: SecretStr = SecretStr("unused")
    speech_model: str = "Systran/faster-whisper-large-v3"
    speech_socket: Path | None = None
    speaker_engine: Path = Path("engines/speakers/run")
    embedding_base_url: str = "http://127.0.0.1:8751/v1"
    embedding_api_key: SecretStr = SecretStr("unused")
    embedding_model: str = "ibm-granite/granite-embedding-97m-multilingual-r2"
    # How long after a poll of a subscription's feed the next one is due.
    poll_minutes: PositiveInt = 60
    # The RSSHub instance that serves the routes a reader subscribes to as rsshub://; the
    # default is the one that engines/rsshub starts.
    rsshub_base_url: Annotated[str, AfterValidator(instance_address)] = "http://127.0.0.1:1200"
    # The key that instance asks every request for, as its ACCESS_KEY: needed where others use
    # this machine, as engines/rsshub/README.md says; none by default.
    rsshub_access_key: SecretStr | None = None

    def chat_efforts(self, name: str) -> list[ReasoningEffort]:
        if name in self.chat_reasoning_efforts:
            return list(dict.fromkeys(self.chat_reasoning_efforts[name]))
        if name in GLM_THREE_LEVEL_MODELS:
            return ["low", "high", "max"]
        if name == "glm-5.2":
            return ["none", "high", "max"]
        if name in {"gpt-6.1-terra", "gpt-6-luna"}:
            return ["none", "low", "medium", "high", "xhigh", "max"]
        if name in {"gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol"}:
            if name == "gpt-6.3-astra" and self.wire_api == WireApi.CHAT_COMPLETIONS:
                return ["low", "medium", "high", "xhigh"]
            return ["low", "medium", "high", "xhigh", "max"]
        return []

    def default_chat_effort(self, name: str) -> ReasoningEffort | None:
        # Keep the configured Coding Plan behaviour on the regular GLM API too, where
        # aliases such as medium are refused, unless the relay explicitly accepts them.
        effort = self.glm_reasoning_efforts.get(name) if name in self.glm_models else None
        choices = self.chat_efforts(name)
        if effort is None or effort in choices or not choices:
            return effort
        if name in GLM_THREE_LEVEL_MODELS:
            effort = GLM_ALIASES.get(effort, effort)
        elif name == "glm-5.2":
            if effort in ("none", "minimal"):
                effort = "none"
            else:
                effort = "max" if effort in ("xhigh", "max") else "high"
        return effort if effort in choices else None
