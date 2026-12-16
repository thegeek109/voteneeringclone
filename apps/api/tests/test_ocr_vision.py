"""The vision-model OCR providers and the accuracy script, with canned model
answers only: no network, no database."""

import copy
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest
from PIL import Image

from app.core.config import settings
from app.core.startup import production_problems
from app.services import ocr_vision
from app.services.ocr import OcrError, get_ocr_provider, to_screen
from app.services.ocr_vision import (
    AnthropicOcrProvider,
    OpenAICompatOcrProvider,
    parse_json_text,
    parse_reading,
    prepare_image,
)

API_ROOT = Path(__file__).resolve().parents[1]
TRACKED = ["PDP", "APC", "ADC", "LP", "NDC"]
# The 2023 ballot (no NDC), as on the sample sheet ec8a-01.
BALLOT_2023 = ["A", "AA", "AAC", "ADC", "ADP", "APC", "APGA", "APM", "APP", "BP", "LP",
               "NNPP", "NRM", "PDP", "PRP", "SDP", "YPP", "ZLP"]
VOTES = {"APC": 30, "APGA": 1, "LP": 3, "PDP": 48}
WORDS = {"APC": "THIRTY", "APGA": "ONE", "LP": "THREE", "PDP": "FOURTY EIGHT"}


def n(value, unsure=False, alternatives=()):
    return {"value": value, "unsure": unsure, "alternatives": list(alternatives)}


def t(value, unsure=False):
    return {"value": value, "unsure": unsure}


def place(name, code):
    return {"name": t(name), "code": t(code)}


def sheet():
    """What a model answers for the sample sheet ec8a-01 (2023 governorship)."""
    return {
        "is_ec8a": True,
        "title": t("2023 GOVERNORSHIP ELECTION"),
        "sn": t("3606"),
        "header": {"state": place("PLATEAU", "031"), "lga": place("MIKANG", "12"),
                   "ward": place("GARKAWA CENTRAL", "02"), "polling_unit": place("NLA", "006")},
        "fields": {"registered": n(119), "accredited": n(83), "issued": n(119), "unused": n(36),
                   "spoiled": n(0), "rejected": n(1), "valid": n(82), "used": n(83)},
        "parties": [
            {"row": i, "party": code, "figure": n(VOTES.get(code, 0)),
             "words": t(WORDS.get(code))}
            for i, code in enumerate(BALLOT_2023, start=1)
        ],
        "table_total": n(82),
    }


def jpeg(width=32, height=16) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="JPEG")
    return out.getvalue()


# --- Parsing a reading ---------------------------------------------------------------------


def test_the_sample_sheet_maps_to_tracked_parties_and_others():
    out = parse_reading(sheet(), ballot=BALLOT_2023)
    assert out.fields["registered"] == 119 and out.fields["valid"] == 82
    assert out.parties["PDP"] == 48 and out.parties["A"] == 0
    assert out.pu_code == "31-12-02-006"  # state boxes "031" -> "31"
    assert (out.sn, out.title, out.table_total) == ("3606", "2023 GOVERNORSHIP ELECTION", 82)
    assert out.unsure == frozenset()
    assert out.party_words == WORDS

    screen = to_screen(out, ballot=BALLOT_2023, tracked=TRACKED)
    r = screen.reading
    # NDC is not on the 2023 ballot; OTHERS adds up every other row (APGA 1).
    assert list(r.figures.parties) == ["ADC", "APC", "LP", "PDP", "OTHERS"]
    assert dict(r.figures.parties) == {"ADC": 0, "APC": 30, "LP": 3, "PDP": 48, "OTHERS": 1}
    assert r.party_words == {"APC": "THIRTY", "LP": "THREE", "PDP": "FOURTY EIGHT"}
    assert screen.sn == "3606"


def test_an_illegible_value_is_null_and_unsure_whatever_the_model_says():
    data = sheet()
    data["fields"]["accredited"] = n(None, unsure=False)  # model forgot the flag
    data["fields"]["spoiled"] = n("O")  # a letter, not a number
    data["fields"]["rejected"] = n(-1)
    data["fields"]["issued"] = n(True)
    data["table_total"] = n(82.0)
    out = parse_reading(data, ballot=BALLOT_2023)
    for key in ("accredited", "spoiled", "rejected", "issued"):
        assert out.fields[key] is None
        assert key in out.unsure
    assert out.table_total is None and "table_total" in out.unsure


def test_unsure_figures_keep_their_alternatives_for_suggestions():
    data = sheet()
    data["parties"][13]["figure"] = n(43, unsure=True, alternatives=[48, 43, -2])
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.parties["PDP"] == 43
    assert "party:PDP" in out.unsure
    assert out.alternatives["party:PDP"] == (48,)  # the reading itself and junk removed
    # Alternatives on a sure value are dropped.
    data = sheet()
    data["fields"]["valid"] = n(82, alternatives=[87])
    assert "valid" not in parse_reading(data, ballot=BALLOT_2023).alternatives


def test_a_misread_abbreviation_is_matched_by_its_row_number():
    data = sheet()
    data["parties"][6]["party"] = "APG A"  # normalised: APGA
    data["parties"][13]["party"] = "P0P"  # misread PDP, row 14
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.parties["APGA"] == 1
    assert out.parties["PDP"] == 48
    assert "party:PDP" not in out.unsure


def test_a_missing_row_leaves_others_for_the_agent_not_added_up_wrong():
    data = sheet()
    del data["parties"][6]  # APGA's row not reported
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.parties["APGA"] is None and "party:APGA" in out.unsure
    r = to_screen(out, ballot=BALLOT_2023, tracked=TRACKED).reading
    assert r.figures.parties["OTHERS"] is None
    assert "party:OTHERS" in r.unsure


def test_two_rows_for_one_party_that_disagree_are_not_read():
    data = sheet()
    data["parties"].append({"row": None, "party": "PDP", "figure": n(84), "words": t(None)})
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.parties["PDP"] is None and "party:PDP" in out.unsure
    assert "PDP" not in out.party_words


def test_header_problems_are_unsure_not_guessed():
    data = sheet()
    data["header"]["ward"]["code"] = t(None, unsure=True)
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.pu_code is None and "pu_code" in out.unsure

    data = sheet()
    data["header"]["polling_unit"]["code"] = t("0 0 6", unsure=True)
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.pu_code == "31-12-02-006" and "pu_code" in out.unsure

    data = sheet()
    data["sn"] = t("36O6")
    out = parse_reading(data, ballot=BALLOT_2023)
    assert out.sn is None and "sn" in out.unsure


def test_words_unsure_and_empty_words():
    data = sheet()
    data["parties"][5]["words"] = t("THIRTY", unsure=True)
    data["parties"][10]["words"] = t("  ")
    out = parse_reading(data, ballot=BALLOT_2023)
    assert "words:APC" in out.unsure
    assert "LP" not in out.party_words


def test_a_photo_that_is_not_an_ec8a_is_not_retried():
    with pytest.raises(OcrError) as caught:
        parse_reading({**sheet(), "is_ec8a": False}, ballot=BALLOT_2023)
    assert caught.value.retryable is False


def test_json_text_with_a_fence_or_chatter_is_read_and_junk_is_refused():
    assert parse_json_text('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_text('Here it is: {"a": 1} done') == {"a": 1}
    with pytest.raises(OcrError) as caught:
        parse_json_text("I could not read it")
    assert caught.value.retryable is True


# --- The image sent to the model ------------------------------------------------------------------


def _size(data: bytes):
    return Image.open(io.BytesIO(data)).size


def test_a_large_photo_is_scaled_to_the_long_edge_and_a_small_one_is_not():
    out = prepare_image(jpeg(4000, 3000), long_edge=2000)
    assert out[:3] == b"\xff\xd8\xff"
    assert _size(out) == (2000, 1500)
    assert _size(prepare_image(jpeg(300, 200), long_edge=2000)) == (300, 200)


def test_the_phone_rotation_is_applied():
    image = Image.new("RGB", (400, 200), "white")
    exif = Image.Exif()
    exif[0x0112] = 6  # rotated 90 degrees
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    assert _size(prepare_image(buffer.getvalue(), long_edge=2000)) == (200, 400)


def test_a_pdf_page_is_rendered_to_the_long_edge():
    buffer = io.BytesIO()
    Image.new("RGB", (700, 1000), "white").save(buffer, format="PDF")
    out = prepare_image(buffer.getvalue(), long_edge=2000)
    width, height = _size(out)
    assert abs(height - 2000) <= 2 and abs(width - 1400) <= 2


def test_a_file_that_is_not_an_image_is_refused_for_good():
    for data in (b"not an image", b"%PDF-1.7 broken"):
        with pytest.raises(OcrError) as caught:
            prepare_image(data)
        assert caught.value.retryable is False


# --- Anthropic ---------------------------------------------------------------------------------------


class FakeAnthropic:
    def __init__(self, *, text=None, stop_reason="end_turn", error=None):
        self.calls = []
        self.text = json.dumps(sheet()) if text is None else text
        self.stop_reason = stop_reason
        self.error = error
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            model=kwargs["model"], stop_reason=self.stop_reason,
            content=[SimpleNamespace(type="thinking", thinking=""),
                     SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=3000, output_tokens=1500,
                                  cache_read_input_tokens=0, cache_creation_input_tokens=0),
        )


def claude(client, model="claude-haiku-5-5"):
    return AnthropicOcrProvider(api_key="test", model=model, client=client)


def test_anthropic_sends_the_image_and_schema_and_reports_cost():
    client = FakeAnthropic()
    provider = claude(client)
    out = provider.read(jpeg(), ballot=BALLOT_2023)
    assert out.fields["valid"] == 82 and out.parties["PDP"] == 48

    [call] = client.calls
    assert call["model"] == "claude-haiku-5-5"
    # No strict schema: the API refuses one this size (HTTP 400).
    assert call["output_config"] == {"effort": "medium"}
    assert "thinking" not in call and "temperature" not in call
    image, text = call["messages"][0]["content"]
    assert image["source"]["media_type"] == "image/jpeg"
    assert "A, AA, AAC" in text["text"]
    assert "Never guess" in call["system"]

    assert (provider.model, provider.model_version) == ("anthropic:claude-haiku-5-5",
                                                        ocr_vision.PROMPT_VERSION)
    # Haiku 5.5: $0.10 in, $0.50 out per million tokens.
    assert provider.last_usage.cost_usd == pytest.approx(0.00105)
    assert out.raw["reading"]["sn"]["value"] == "3606"
    assert out.raw["usage"]["input_tokens"] == 3000
    json.dumps(out.raw)  # stored as JSONB


def test_anthropic_refusal_and_cut_off_answers():
    with pytest.raises(OcrError) as caught:
        claude(FakeAnthropic(stop_reason="refusal")).read(jpeg(), ballot=BALLOT_2023)
    assert caught.value.retryable is False
    with pytest.raises(OcrError) as caught:
        claude(FakeAnthropic(stop_reason="max_tokens", text='{"is_ec8a": tr')).read(
            jpeg(), ballot=BALLOT_2023)
    assert caught.value.retryable is True


REQUEST = httpx.Request("POST", "https://api.example.test/v1/messages")


def _status_error(module, cls, code):
    return getattr(module, cls)("error", response=httpx.Response(code, request=REQUEST), body=None)


@pytest.mark.parametrize(("error", "retryable"), [
    (_status_error(anthropic, "RateLimitError", 429), True),
    (_status_error(anthropic, "InternalServerError", 500), True),
    (_status_error(anthropic, "AuthenticationError", 401), True),
    (anthropic.APITimeoutError(request=REQUEST), True),
    (anthropic.APIConnectionError(request=REQUEST), True),
    (_status_error(anthropic, "BadRequestError", 400), False),
])
def test_anthropic_errors_say_whether_to_try_again(error, retryable):
    with pytest.raises(OcrError) as caught:
        claude(FakeAnthropic(error=error)).read(jpeg(), ballot=BALLOT_2023)
    assert caught.value.retryable is retryable
    assert "test" not in str(caught.value)  # never the key


# --- OpenAI-compatible --------------------------------------------------------------------------------


class FakeOpenAI:
    def __init__(self, *, content=None, finish_reason="stop", error=None):
        self.calls = []
        self.content = json.dumps(sheet()) if content is None else content
        self.finish_reason = finish_reason
        self.error = error
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            model=kwargs["model"],
            choices=[SimpleNamespace(finish_reason=self.finish_reason,
                                     message=SimpleNamespace(content=self.content))],
            usage=SimpleNamespace(prompt_tokens=2000, completion_tokens=1000),
        )


def compat(client, prices=None):
    return OpenAICompatOcrProvider(name="qwen", api_key="test", base_url="https://x.test/v1",
                                   model="qwen3-vl-plus", client=client, prices=prices)


def test_openai_compatible_sends_a_data_url_in_json_mode():
    client = FakeOpenAI(content="```json\n" + json.dumps(sheet()) + "\n```")
    provider = compat(client, prices=(0.2, 1.6))
    out = provider.read(jpeg(), ballot=BALLOT_2023)
    assert out.parties["APC"] == 30
    [call] = client.calls
    assert call["response_format"] == {"type": "json_object"}
    system, user = call["messages"]
    assert system["role"] == "system" and "JSON" in system["content"]
    assert user["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert provider.model == "qwen:qwen3-vl-plus"
    assert provider.last_usage.cost_usd == pytest.approx((2000 * 0.2 + 1000 * 1.6) / 1e6)


def test_openai_compatible_without_prices_has_no_cost_and_bad_json_is_retried():
    provider = compat(FakeOpenAI())
    provider.read(jpeg(), ballot=BALLOT_2023)
    assert provider.last_usage.cost_usd is None
    with pytest.raises(OcrError) as caught:
        compat(FakeOpenAI(content="sorry")).read(jpeg(), ballot=BALLOT_2023)
    assert caught.value.retryable is True
    with pytest.raises(OcrError) as caught:
        compat(FakeOpenAI(finish_reason="content_filter")).read(jpeg(), ballot=BALLOT_2023)
    assert caught.value.retryable is False


@pytest.mark.parametrize(("error", "retryable"), [
    (_status_error(openai, "RateLimitError", 429), True),
    (openai.APIConnectionError(request=REQUEST), True),
    (_status_error(openai, "BadRequestError", 400), False),
])
def test_openai_compatible_errors_say_whether_to_try_again(error, retryable):
    with pytest.raises(OcrError) as caught:
        compat(FakeOpenAI(error=error)).read(jpeg(), ballot=BALLOT_2023)
    assert caught.value.retryable is retryable


# --- Choosing a provider by setting ----------------------------------------------------------------


@pytest.fixture
def no_keys(monkeypatch):
    for name in ("anthropic_api_key", "ocr_qwen_api_key", "ocr_qwen_base_url",
                 "ocr_qwen_model", "ocr_deepseek_api_key"):
        monkeypatch.setattr(settings, name, None)


def test_the_provider_is_chosen_by_setting(monkeypatch, no_keys):
    monkeypatch.setattr(settings, "ocr_provider", "anthropic")
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        get_ocr_provider()
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    monkeypatch.setattr(settings, "ocr_anthropic_model", "claude-haiku-5-5")
    provider = get_ocr_provider()
    assert isinstance(provider, AnthropicOcrProvider)
    assert provider.model == "anthropic:claude-haiku-5-5"

    monkeypatch.setattr(settings, "ocr_provider", "qwen")
    monkeypatch.setattr(settings, "ocr_qwen_api_key", "test")
    with pytest.raises(RuntimeError, match="OCR_QWEN_BASE_URL, OCR_QWEN_MODEL"):
        get_ocr_provider()

    monkeypatch.setattr(settings, "ocr_provider", "deepseek")
    monkeypatch.setattr(settings, "ocr_deepseek_api_key", "test")
    provider = get_ocr_provider()
    assert provider.model == "deepseek:deepseek-flash"

    monkeypatch.setattr(settings, "ocr_provider", "tesseract")
    with pytest.raises(RuntimeError, match="not known"):
        get_ocr_provider()


def test_empty_settings_count_as_unset():
    from app.core.config import Settings

    s = Settings(database_url="postgresql://x@127.0.0.1/x", anthropic_api_key="",
                 ocr_qwen_price_in="", ocr_qwen_base_url="  ")
    assert (s.anthropic_api_key, s.ocr_qwen_price_in, s.ocr_qwen_base_url) == (None, None, None)


def test_production_refuses_a_real_provider_without_its_key(monkeypatch, no_keys):
    from app.core.config import Settings

    s = Settings(database_url="postgresql://x@127.0.0.1/x", environment="production",
                 ocr_provider="anthropic", anthropic_api_key="", sms_provider="ebulksms",
                 ebulksms_username="sms@example.org", ebulksms_api_key="test-sms-key",
                 storage_provider="r2", r2_account_id="a", r2_access_key_id="i", r2_secret_access_key="s",
                 r2_bucket="b", cookie_secure=True, secret_key="k" * 40)
    assert production_problems(s) == ["OCR_PROVIDER is 'anthropic' but ANTHROPIC_API_KEY is not set."]
    s = s.model_copy(update={"anthropic_api_key": "test"})
    assert production_problems(s) == []


# --- The accuracy script ---------------------------------------------------------------------------


@pytest.fixture
def ocr_eval():
    spec = importlib.util.spec_from_file_location("ocr_eval", API_ROOT / "scripts" / "ocr_eval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_scoring_tells_the_dangerous_errors_apart(ocr_eval):
    answer = {"valid": "82", "PDP": "48", "APC": "30", "LP": "3", "NDC": "", "sn": "3606",
              "registered": "119"}
    values = {"valid": 82, "PDP": 43, "APC": 38, "LP": None, "NDC": None, "sn": "03606",
              "registered": 119}
    scores = ocr_eval.score(values, {"PDP", "registered"}, answer)
    assert scores == {"valid": "correct", "PDP": "flagged", "APC": "danger", "LP": "missing",
                      "sn": "correct", "registered": "correct"}  # NDC: no answer, not scored


def test_answers_csv_is_created_with_the_header_only(ocr_eval, tmp_path):
    answers, created = ocr_eval.load_answers(tmp_path)
    assert (answers, created) == ({}, True)
    assert (tmp_path / "answers.csv").read_text(encoding="utf-8").strip() == (
        "file,registered,accredited,issued,unused,spoiled,rejected,valid,used,"
        "PDP,APC,ADC,LP,NDC,OTHERS,table_total,sn")
    assert ocr_eval.load_answers(tmp_path)[1] is False


def test_the_script_skips_providers_without_keys(ocr_eval, tmp_path, no_keys, capsys):
    (tmp_path / "ec8a-01.jpg").write_bytes(jpeg())
    assert ocr_eval.main(["--samples", str(tmp_path)]) == 1
    printed = capsys.readouterr().out
    assert "Created" in printed and "header row only" in printed
    assert "anthropic: skipped, ANTHROPIC_API_KEY not set." in printed
    assert "qwen: skipped, OCR_QWEN_API_KEY, OCR_QWEN_BASE_URL, OCR_QWEN_MODEL not set." in printed
    assert "deepseek: skipped, OCR_DEEPSEEK_API_KEY not set." in printed
    assert "ec8a-01.jpg: no row in answers.csv" in printed


def test_the_script_reads_scores_and_reports_side_by_side(ocr_eval, tmp_path):
    (tmp_path / "ec8a-01.jpg").write_bytes(jpeg())
    (tmp_path / "ec8a-02.png").write_bytes(jpeg())
    (tmp_path / "notes.txt").write_text("not a sample")
    (tmp_path / "answers.csv").write_text(
        "file,registered,accredited,issued,unused,spoiled,rejected,valid,used,"
        "PDP,APC,ADC,LP,NDC,OTHERS,table_total,sn\n"
        "ec8a-01.jpg,119,83,119,36,0,1,82,83,48,30,0,3,,1,82,3606\n", encoding="utf-8")
    answers, _ = ocr_eval.load_answers(tmp_path)
    files = ocr_eval.sample_files(tmp_path)
    assert [p.name for p in files] == ["ec8a-01.jpg", "ec8a-02.png"]

    good = ocr_eval.Runner("anthropic:claude-haiku-5-5", lambda: claude(FakeAnthropic()))
    wrong = copy.deepcopy(sheet())
    wrong["parties"][13]["figure"] = n(43)  # PDP, confident and wrong
    wrong["parties"][5]["figure"] = n(38, unsure=True)  # APC, wrong but flagged
    wrong["fields"]["used"] = n(None, unsure=True)
    bad = ocr_eval.Runner("anthropic:claude-sonnet-5-5",
                          lambda: claude(FakeAnthropic(text=json.dumps(wrong)), "claude-sonnet-5-5"))
    broken = ocr_eval.Runner("qwen:qwen3-vl-plus", lambda: compat(FakeOpenAI(content="no")))
    ocr_eval.run([good, bad, broken], files, BALLOT_2023, answers, parallel=2)

    first = good.forms[0]
    # 16 scored columns; NDC (not on the 2023 ballot) is blank, so 15.
    assert set(first["scores"].values()) == {"correct"} and len(first["scores"]) == 15
    assert good.forms[1]["scores"] is None  # no answer row: read, not scored
    scores = bad.forms[0]["scores"]
    assert (scores["PDP"], scores["APC"], scores["used"]) == ("danger", "flagged", "missing")
    assert "error" in broken.forms[0] and set(broken.forms[0]["scores"].values()) == {"missing"}

    text = ocr_eval.report([good, bad, broken])
    assert "DANGER ec8a-01.jpg PDP: read 43, answer 48" in text
    assert "cost per form: $0.00105" in text  # Haiku
    assert "cost per form: $0.02100" in text  # Sonnet: 3000 x $2 + 1500 x $10 per million
    assert "forms 2, failed 2 (The model's answer was not valid JSON.)" in text
    assert "forms 2, failed 0" in text
    line = next(x for x in text.splitlines() if x.startswith("PDP "))
    # correct/flagged/danger/missing per provider, side by side.
    assert line.replace(" ", "") == "PDP1/0/0/00/0/1/00/0/0/1"
