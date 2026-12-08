import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import httpx2
import openai
import pytest

from infonium import api
from infonium.library import LOCAL_OWNER
from infonium.reasons import MODEL_FAILED, WITHHELD, said_of, told_reason
from tests.service import new_owner

# Which group of the settings page a failure's reason leads to by 「去设置」, as
# web/src/settingscauses.ts reads the reasons the service gives (docs/reference.md, "The settings
# page"): the module is the app's own, compiled by the compiler the app is built with and run by
# node, and the reasons are the service's own, made from its wording and from failures of its
# own kinds, so that a change of either wording that parts them fails here.
WEB = Path(__file__).parent.parent / "web"
ANSWERER = """
const { readFileSync } = require("fs");
const { transpileModule } = require("typescript");
const compilerOptions = { module: "commonjs", target: "es2022" };
const source = readFileSync("src/settingscauses.ts", "utf8");
const compiled = transpileModule(source, { compilerOptions });
const causes = {};
new Function("exports", "require", compiled.outputText)(causes, require);
const reasons = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify(reasons.map((reason) => causes.causeGroup(reason) ?? null)));
"""
MODEL = "glm-5.3"
RELAY = "relay.example.test:8443"
ENGINE = "engine.test"


def groups_of(reasons: list[str]) -> list[str | None]:
    node = shutil.which("node")
    if node is None or not (WEB / "node_modules" / "typescript").exists():
        pytest.skip("node or the app's own packages not found: run make install")
    answered = subprocess.run(
        [node, "-e", ANSWERER],
        cwd=WEB,
        input=json.dumps(reasons),
        capture_output=True,
        text=True,
        check=True,
    )
    groups: list[str | None] = json.loads(answered.stdout)
    return groups


def unanswered(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("connection refused", request=request)


def busy(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(503, text="the upstream is busy")


def failures_at(endpoint: str, asking: Callable[[openai.OpenAI], object]) -> list[openai.APIError]:
    # The failures of a request to an endpoint: one it refuses, and one it does not answer.
    failures = []
    for answer in (busy, unanswered):
        client = openai.OpenAI(
            base_url=f"https://{endpoint}/v1",
            api_key="unused",
            max_retries=0,
            http_client=httpx2.Client(transport=httpx2.MockTransport(answer)),
        )
        with pytest.raises(openai.APIError) as raised:
            asking(client)
        failures.append(raised.value)
    return failures


def asked_of_a_model(client: openai.OpenAI) -> object:
    return client.responses.create(model="m", input="?")


def asked_to_transcribe(client: openai.OpenAI) -> object:
    return client.audio.transcriptions.create(file=("a.wav", b"RIFF", "audio/wav"), model="m")


def test_a_model_that_cannot_be_reached_failed_or_is_not_offered_leads_to_the_models_group() -> (
    None
):
    model_failures = failures_at(RELAY, asked_of_a_model)
    reasons = {
        "a model's failure, as the admin is told it": [
            told_reason(failure, LOCAL_OWNER) for failure in model_failures
        ],
        "a model's failure, as another account is told it": [
            told_reason(failure, new_owner()) for failure in model_failures
        ],
        "a model chosen that cannot be reached": [
            api.MODEL_AWAY.format(model=MODEL),
            api.NO_GLM_KEY.format(model=MODEL),
        ],
        "a model chosen that is not offered": [
            api.NOT_OFFERED.format(
                model="gpt-0", models=api.NAMES_BETWEEN.join(api.offered_models())
            )
        ],
        "a reason after the app's own words": [f"Writing failed: {MODEL_FAILED}"],
    }
    for told, said in reasons.items():
        assert groups_of(said) == ["models"] * len(said), f"{told} does not lead to 模型: {said}"


def test_a_cause_the_settings_page_cannot_change_leads_nowhere() -> None:
    engine_failures = failures_at(ENGINE, asked_to_transcribe)
    reasons = [
        WITHHELD,
        *(told_reason(failure, LOCAL_OWNER) for failure in engine_failures),
        said_of(subprocess.CalledProcessError(1, ["ffmpeg", "-i", "a"], stderr=b"bad input\n")),
        api.NO_SESSION,
        api.OTHER_SITE,
        api.ADMIN_ALONE,
        "http://127.0.0.1:9/feeds/broken.xml answered 500 Internal Server Error",
    ]
    assert groups_of(reasons) == [None] * len(reasons), reasons
