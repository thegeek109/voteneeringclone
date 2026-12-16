"""Reading an EC8A with a vision model: the real OcrProviders.

Two kinds, the same prompt and the same JSON:

- ``AnthropicOcrProvider``: Claude, with the JSON schema enforced by the API
  (structured outputs).
- ``OpenAICompatOcrProvider``: any OpenAI-compatible chat API that takes
  images (Qwen via Alibaba Model Studio, DeepSeek). JSON mode, then checked
  here.

The model gets a copy of the photo (a PDF's first page rendered to an image)
scaled so the long side is about ``settings.ocr_image_long_edge`` px. The
stored original is never changed.

The model reports what is written, value by value, each with ``unsure``. An
illegible value is null and unsure, never a guess; ``parse_reading`` enforces
that whatever the model sends. It turns the JSON into an ``OcrOutput`` (every
ballot party by code), which ``to_screen`` in ``ocr.py`` maps to the tracked
parties and OTHERS. OCR values are stored on their own; they never overwrite
agent figures, never approve and never publish.
"""

from __future__ import annotations

import base64
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.services.checks import TABLE_TOTAL, party_key
from app.services.ec8a import EC8A_FIELDS
from app.services.ocr import FIELD_KEYS, OcrError, OcrOutput
from app.services.sheet_header import read_header

# Change when the prompt or schema changes: a photo is read again by a new
# version (extracted_results is unique per photo, model and version).
# ec8a-vision-2: the full title (every line) and the election type on its own.
PROMPT_VERSION = "ec8a-vision-2"

# US dollars per million input / output tokens.
ANTHROPIC_PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}

# Key in ``unsure`` for the S/N (the checks ignore keys they do not know).
SN_KEY = "sn"


# --- The prompt and the JSON it asks for ----------------------------------------------

SYSTEM_PROMPT = """\
You read photos of Nigerian election result sheets (INEC Form EC8A, "Statement \
of Result of Poll from Polling Unit") and report exactly what is written on \
them, as JSON. People check every value you report against the paper sheet, \
so a value you are not sure of must be marked unsure, and a value you cannot \
read must be null. Never guess, and never work a value out from other values.

What the sheet looks like:
- Often a pale blue carbon copy with low contrast, photographed at an angle. \
Figures are handwritten. Zeros are often written as a circle or a letter "O": \
read them as 0.
- Header: the title, often on two or more lines: the year and "GENERAL \
ELECTION", and a line naming the election (e.g. "PRESIDENTIAL ELECTION", \
"SENATORIAL ELECTION", "HOUSE OF REPRESENTATIVES ELECTION", "GOVERNORSHIP \
ELECTION", "STATE HOUSE OF ASSEMBLY ELECTION"), printed or written in; "S/N" \
printed at the top right; State, Local Government Area, Registration Area \
(the ward) and Polling Unit, each with a name on a line and a code in digit \
boxes on the right (often three boxes each, e.g. 0 3 1).
- Eight numbered lines, in this order: 1 voters on the register (registered), \
2 accredited voters (accredited), 3 ballot papers issued (issued), 4 unused \
ballot papers (unused), 5 spoiled ballot papers (spoiled), 6 rejected ballots \
(rejected), 7 total valid votes (valid), 8 total used ballot papers (used).
- A party table: S/N, party abbreviation, votes in figures, votes in words, \
then the polling agent's name and signature. Words are often written only on \
rows with votes, and are often misspelled (e.g. "FOURTY EIGHT").
- "TOTAL VALID VOTES" written in figures under the table.
- Ignore the polling agents' names and signatures, the stamp, the presiding \
officer's name and signature, and the date.

Rules:
- Report every row of the party table, top to bottom, with its S/N and the \
party abbreviation exactly as printed.
- Report each figure exactly as written, even if the figures do not add up. \
Do not correct arithmetic.
- "unsure": true when a value is unclear: faint, smudged, overwritten, \
crossed out, cut off, or a digit that could be another digit (1/7, 3/8, 5/6, \
0/6, 4/9). For an unsure figure, list in "alternatives" the other readings \
you considered (empty list otherwise).
- A value you cannot read, or a cell that is empty, is null with \
"unsure": true. A figure cell holding a dash is null and unsure too.
- Words: copy them as written, spelling mistakes included; null if the cell \
is empty.
- "title": every line of the title, top to bottom, joined with " - ", \
including the line naming the election. Do not shorten it.
- "election_type": which election the sheet says it is for, as printed: \
"PRESIDENTIAL", "SENATORIAL", "HOUSE OF REPRESENTATIVES", "GOVERNORSHIP" or \
"STATE HOUSE OF ASSEMBLY"; null with "unsure": true if the sheet does not \
say or you cannot read it. Never guess it from the party list.
- Codes and the S/N are text: copy every box as written, keep leading \
zeros, digits only (no spaces).
- If the photo is not a Form EC8A at all, set "is_ec8a" to false.

Answer with one JSON object only, in this shape:
{"is_ec8a": true,
 "title": {"value": "2023 GENERAL ELECTION - GOVERNORSHIP ELECTION", "unsure": false},
 "election_type": {"value": "GOVERNORSHIP", "unsure": false},
 "sn": {"value": "3606", "unsure": false},
 "header": {"state": {"name": {"value": "PLATEAU", "unsure": false}, "code": {"value": "031", "unsure": false}},
            "lga": {...same...}, "ward": {...same...}, "polling_unit": {...same...}},
 "fields": {"registered": {"value": 119, "unsure": false, "alternatives": []}, ...all eight...},
 "parties": [{"row": 1, "party": "A",
              "figure": {"value": 0, "unsure": false, "alternatives": []},
              "words": {"value": null, "unsure": false}}, ...every row...],
 "table_total": {"value": 82, "unsure": false, "alternatives": []}}
"""

def user_prompt(ballot: Sequence[str]) -> str:
    return (
        "Read this Form EC8A. The ballot for this election lists these parties, in "
        f"order: {', '.join(ballot)}. The sheet's party table should show the same "
        "rows; report the rows as they appear on the sheet. Answer with the JSON only."
    )


# --- The image sent to the model ---------------------------------------------------------


def prepare_image(data: bytes, *, long_edge: int | None = None) -> bytes:
    """A JPEG copy for the model: a PDF's first page rendered, the phone's
    rotation applied, scaled down so the long side is at most ``long_edge``."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    long_edge = long_edge or settings.ocr_image_long_edge
    try:
        if data[:5] == b"%PDF-":
            image = _render_pdf(data, long_edge)
        else:
            image = Image.open(io.BytesIO(data))
            image.load()
            image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise OcrError(f"The file could not be opened as an image ({exc}).", retryable=False) from exc
    image = image.convert("RGB")
    if max(image.size) > long_edge:
        scale = long_edge / max(image.size)
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=90)
    return out.getvalue()


def _render_pdf(data: bytes, long_edge: int):
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise ValueError(f"not a readable PDF: {exc}") from exc
    try:
        if len(pdf) < 1:
            raise ValueError("the PDF has no pages")
        page = pdf[0]
        width, height = page.get_size()
        return page.render(scale=long_edge / max(width, height)).to_pil()
    finally:
        pdf.close()


# --- From the model's JSON to an OcrOutput ------------------------------------------------


def _number(item: Any) -> tuple[int | None, bool, tuple[int, ...]]:
    """(value, unsure, alternatives). Null, or anything not a whole number of
    0 or more, is "not read" and unsure."""
    if isinstance(item, Mapping):
        raw, unsure, alts = item.get("value"), item.get("unsure") is True, item.get("alternatives") or ()
    else:
        raw, unsure, alts = item, False, ()
    value = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None
    if value is None:
        unsure = True
    clean = tuple(
        a for a in (alts if isinstance(alts, list | tuple) else ())
        if isinstance(a, int) and not isinstance(a, bool) and a >= 0 and a != value
    )
    return value, unsure, clean


def _text(item: Any) -> tuple[str | None, bool]:
    if isinstance(item, Mapping):
        raw, unsure = item.get("value"), item.get("unsure") is True
    else:
        raw, unsure = item, False
    if raw is None or isinstance(raw, bool) or not isinstance(raw, str | int):
        return None, unsure
    text = str(raw).strip()
    return (text or None), unsure


def _code(item: Any) -> tuple[str | None, bool]:
    text, unsure = _text(item)
    if text is None:
        return None, True
    digits = re.sub(r"\s", "", text)
    if not digits.isdigit():
        return None, True
    return digits, unsure


def normalise_party(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (name or "").upper())


def _pu_code(data: Mapping[str, Any]) -> tuple[str | None, bool]:
    """The PU code from the four boxed codes, as "31-12-02-006". Boxes are
    read as numbers, so three-digit boxes ("014") work (sheet_header)."""
    header = read_header(data)
    return header.pu_code, header.pu_code_unsure


def parse_reading(data: Any, *, ballot: Sequence[str], raw: dict[str, Any] | None = None) -> OcrOutput:
    """Turn the model's JSON into an OcrOutput with every ballot party.

    Party rows are matched to the ballot by abbreviation, then (for a row
    whose abbreviation was misread) by its S/N. A ballot party with no row,
    or with two rows that disagree, is "not read" and unsure, so OTHERS is
    left for the agent to type rather than added up wrong.
    """
    if not isinstance(data, Mapping):
        raise OcrError("The model did not answer with a JSON object.")
    if data.get("is_ec8a") is False:
        raise OcrError("The photo does not look like a Form EC8A.", retryable=False)

    unsure: set[str] = set()
    alternatives: dict[str, tuple[int, ...]] = {}

    def take(key: str, item: Any) -> int | None:
        value, is_unsure, alts = _number(item)
        if is_unsure:
            unsure.add(key)
        if alts and is_unsure:
            alternatives[key] = alts
        return value

    raw_fields = data.get("fields") if isinstance(data.get("fields"), Mapping) else {}
    fields = {key: take(key, raw_fields.get(key)) for key in FIELD_KEYS}
    table_total = take(TABLE_TOTAL, data.get("table_total"))

    by_code = {normalise_party(code): code for code in ballot}
    rows = [r for r in (data.get("parties") or []) if isinstance(r, Mapping)]
    matched: dict[str, list[Mapping[str, Any]]] = {}
    unmatched: list[Mapping[str, Any]] = []
    for row in rows:
        code = by_code.get(normalise_party(str(row.get("party") or "")))
        if code is None:
            unmatched.append(row)
        else:
            matched.setdefault(code, []).append(row)
    for row in unmatched:
        sn = row.get("row")
        if isinstance(sn, int) and not isinstance(sn, bool) and 1 <= sn <= len(ballot):
            code = ballot[sn - 1]
            if code not in matched:
                matched[code] = [row]

    parties: dict[str, int | None] = {}
    party_words: dict[str, str] = {}
    for code in ballot:
        found = matched.get(code, [])
        key = party_key(code)
        readings = [_number(r.get("figure")) for r in found]
        values = {v for v, _, _ in readings}
        if not found or len(values) != 1 or None in values:
            parties[code] = None
            unsure.add(key)
        else:
            value, is_unsure, alts = readings[0]
            parties[code] = value
            if is_unsure or any(u for _, u, _ in readings):
                unsure.add(key)
                if alts:
                    alternatives[key] = alts
        if len(found) == 1:
            words, words_unsure = _text(found[0].get("words"))
            if words:
                party_words[code] = words
                if words_unsure:
                    unsure.add(f"words:{code}")

    pu_code, pu_unsure = _pu_code(data)
    if pu_unsure:
        unsure.add("pu_code")
    sn, sn_unsure = _code(data.get("sn"))
    if sn_unsure:
        unsure.add(SN_KEY)
    title, title_unsure = _text(data.get("title"))
    if title_unsure or title is None:
        unsure.add("title")
    election_type, type_unsure = _text(data.get("election_type"))
    if election_type is not None and type_unsure:
        unsure.add("election_type")

    return OcrOutput(
        raw=raw if raw is not None else {"reading": dict(data)},
        fields=fields,
        parties=parties,
        party_words=party_words,
        table_total=table_total,
        pu_code=pu_code,
        sn=sn,
        title=title,
        unsure=frozenset(unsure),
        alternatives=alternatives,
    )


def parse_json_text(text: str) -> Any:
    """JSON from a model's text answer, allowing a ```json fence around it."""
    text = (text or "").strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                pass
    raise OcrError("The model's answer was not valid JSON.")


# --- Usage and cost ------------------------------------------------------------------------


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    # US dollars, or None when the provider's prices are not set.
    cost_usd: float | None

    def as_dict(self) -> dict[str, Any]:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cost_usd": self.cost_usd}


def cost(input_tokens: int, output_tokens: int, prices: tuple[float, float] | None) -> float | None:
    if prices is None or None in prices:
        return None
    return round((input_tokens * prices[0] + output_tokens * prices[1]) / 1_000_000, 6)


# --- Anthropic -----------------------------------------------------------------------------


class AnthropicOcrProvider:
    """Claude reads the sheet and answers JSON in the prompt's shape.

    No strict output schema: the reading's shape (8 headers, 8 figures with
    alternatives, every party row) is beyond what structured outputs accept
    (at most 16 nullable values, and a size limit on the compiled grammar).
    parse_reading checks every value instead and treats anything missing or
    malformed as not read and unsure, as for the OpenAI-compatible providers."""

    def __init__(self, *, api_key: str, model: str, effort: str = "medium",
                 timeout: float | None = None, client: Any = None,
                 prices: tuple[float, float] | None = None) -> None:
        self.model = f"anthropic:{model}"
        self.model_version = PROMPT_VERSION
        self.api_model = model
        self.effort = effort
        self.prices = prices or ANTHROPIC_PRICES.get(model)
        if client is None:
            import anthropic

            client = anthropic.Anthropic(
                api_key=api_key, timeout=timeout or settings.ocr_timeout_seconds,
                # The job queue retries with backoff; one quick retry here.
                max_retries=1,
            )
        self.client = client
        self.last_usage: Usage | None = None

    def read(self, image: bytes, *, ballot: Sequence[str]) -> OcrOutput:
        import anthropic

        jpeg = prepare_image(image)
        self.last_usage = None
        try:
            response = self.client.messages.create(
                model=self.api_model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                output_config={"effort": self.effort},
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {
                        "type": "base64", "media_type": "image/jpeg",
                        "data": base64.standard_b64encode(jpeg).decode("ascii"),
                    }},
                    {"type": "text", "text": user_prompt(ballot)},
                ]}],
            )
        except (anthropic.BadRequestError, anthropic.NotFoundError,
                anthropic.UnprocessableEntityError) as exc:
            raise OcrError(f"The model refused the request ({_status(exc)}).", retryable=False) from exc
        except anthropic.APIStatusError as exc:
            # 429 / 529: slow down. 401/403 (a key to fix), 5xx: try again later.
            raise _status_error(exc) from exc
        except anthropic.APIConnectionError as exc:  # includes timeouts
            raise OcrError(f"Could not reach the OCR service ({type(exc).__name__}).") from exc

        usage = getattr(response, "usage", None)
        tokens_in = int(getattr(usage, "input_tokens", 0) or 0) + int(
            getattr(usage, "cache_read_input_tokens", 0) or 0) + int(
            getattr(usage, "cache_creation_input_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
        # A local copy: one provider serves several worker threads at once.
        used = Usage(tokens_in, tokens_out, cost(tokens_in, tokens_out, self.prices))
        self.last_usage = used

        if response.stop_reason == "refusal":
            raise OcrError("The model declined to read this photo.", retryable=False)
        if response.stop_reason == "max_tokens":
            raise OcrError("The model's answer was cut off.")
        text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), "")
        data = parse_json_text(text)
        raw = {"provider": "anthropic", "model": getattr(response, "model", self.api_model),
               "prompt_version": PROMPT_VERSION, "reading": data,
               "usage": used.as_dict()}
        return parse_reading(data, ballot=ballot, raw=raw)


RATE_LIMIT_STATUSES = (429, 529)


def _retry_after(exc: Exception) -> float | None:
    """The provider's Retry-After header, in seconds, if it sent one."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    value = headers.get("retry-after") if headers is not None else None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _status_error(exc: Exception) -> OcrError:
    """An HTTP error from the provider: 429 or 529 asks us to slow down."""
    code = getattr(exc, "status_code", None)
    if code in RATE_LIMIT_STATUSES:
        return OcrError(f"The OCR service asked us to slow down ({_status(exc)}).",
                        rate_limited=True, retry_after=_retry_after(exc))
    return OcrError(f"The OCR service answered {_status(exc)}.")


def _status(exc: Exception) -> str:
    """The status and the provider's own error message (never the key)."""
    code = getattr(exc, "status_code", None)
    status = f"HTTP {code}" if code else type(exc).__name__
    body = getattr(exc, "body", None)
    error = body.get("error") if isinstance(body, Mapping) else None
    message = error.get("message") if isinstance(error, Mapping) else None
    if isinstance(message, str) and message.strip():
        return f"{status}: {message.strip()[:300]}"
    return status


# --- OpenAI-compatible (Qwen, DeepSeek) ------------------------------------------------------


class OpenAICompatOcrProvider:
    """A vision model behind an OpenAI-compatible chat API, in JSON mode."""

    def __init__(self, *, name: str, api_key: str, base_url: str, model: str,
                 timeout: float | None = None, client: Any = None,
                 prices: tuple[float, float] | None = None) -> None:
        self.name = name
        self.model = f"{name}:{model}"
        self.model_version = PROMPT_VERSION
        self.api_model = model
        self.prices = prices
        if client is None:
            import openai

            client = openai.OpenAI(api_key=api_key, base_url=base_url,
                                   timeout=timeout or settings.ocr_timeout_seconds, max_retries=1)
        self.client = client
        self.last_usage: Usage | None = None

    def read(self, image: bytes, *, ballot: Sequence[str]) -> OcrOutput:
        import openai

        jpeg = prepare_image(image)
        self.last_usage = None
        data_url = "data:image/jpeg;base64," + base64.standard_b64encode(jpeg).decode("ascii")
        try:
            response = self.client.chat.completions.create(
                model=self.api_model,
                max_tokens=8000,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                        {"type": "text", "text": user_prompt(ballot)},
                    ]},
                ],
            )
        except (openai.BadRequestError, openai.NotFoundError,
                openai.UnprocessableEntityError) as exc:
            raise OcrError(f"The model refused the request ({_status(exc)}).", retryable=False) from exc
        except openai.APIStatusError as exc:
            raise _status_error(exc) from exc
        except openai.APIConnectionError as exc:  # includes timeouts
            raise OcrError(f"Could not reach the OCR service ({type(exc).__name__}).") from exc

        usage = getattr(response, "usage", None)
        tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
        used = Usage(tokens_in, tokens_out, cost(tokens_in, tokens_out, self.prices))
        self.last_usage = used

        choice = response.choices[0] if response.choices else None
        if choice is None:
            raise OcrError("The model sent no answer.")
        if choice.finish_reason == "length":
            raise OcrError("The model's answer was cut off.")
        if choice.finish_reason == "content_filter":
            raise OcrError("The model declined to read this photo.", retryable=False)
        data = parse_json_text(choice.message.content or "")
        raw = {"provider": self.name, "model": getattr(response, "model", self.api_model),
               "prompt_version": PROMPT_VERSION, "reading": data,
               "usage": used.as_dict()}
        return parse_reading(data, ballot=ballot, raw=raw)


# --- Building providers from settings ---------------------------------------------------------

PROVIDER_NAMES = ("anthropic", "qwen", "deepseek")


def missing_settings(name: str, s=None) -> list[str]:
    """Environment variables a provider still needs (names only)."""
    s = s or settings
    if name == "anthropic":
        return [] if s.anthropic_api_key else ["ANTHROPIC_API_KEY"]
    if name == "qwen":
        return [var for var, value in (("OCR_QWEN_API_KEY", s.ocr_qwen_api_key),
                                       ("OCR_QWEN_BASE_URL", s.ocr_qwen_base_url),
                                       ("OCR_QWEN_MODEL", s.ocr_qwen_model)) if not value]
    if name == "deepseek":
        return [var for var, value in (("OCR_DEEPSEEK_API_KEY", s.ocr_deepseek_api_key),
                                       ("OCR_DEEPSEEK_BASE_URL", s.ocr_deepseek_base_url),
                                       ("OCR_DEEPSEEK_MODEL", s.ocr_deepseek_model)) if not value]
    raise ValueError(f"Unknown OCR provider {name!r}.")


def build_provider(name: str, *, model: str | None = None, s=None):
    """A provider from settings. Raises RuntimeError naming what is missing."""
    s = s or settings
    missing = missing_settings(name, s)
    if missing:
        raise RuntimeError(f"OCR_PROVIDER={name} needs {', '.join(missing)} (set in .env).")
    if name == "anthropic":
        return AnthropicOcrProvider(api_key=s.anthropic_api_key, model=model or s.ocr_anthropic_model,
                                    effort=s.ocr_anthropic_effort, timeout=s.ocr_timeout_seconds)
    if name == "qwen":
        return OpenAICompatOcrProvider(
            name="qwen", api_key=s.ocr_qwen_api_key, base_url=s.ocr_qwen_base_url,
            model=model or s.ocr_qwen_model, timeout=s.ocr_timeout_seconds,
            prices=(s.ocr_qwen_price_in, s.ocr_qwen_price_out))
    return OpenAICompatOcrProvider(
        name="deepseek", api_key=s.ocr_deepseek_api_key, base_url=s.ocr_deepseek_base_url,
        model=model or s.ocr_deepseek_model, timeout=s.ocr_timeout_seconds,
        prices=(s.ocr_deepseek_price_in, s.ocr_deepseek_price_out))


# The field labels, for reports.
FIELD_LABELS = {f.key: f.label for f in EC8A_FIELDS}
