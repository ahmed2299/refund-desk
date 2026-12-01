"""Deterministic, key-free multilingual fake LLM provider.

Handles Arabic, English, Franco-Arab, mixed sentences, Arabic-Indic digits,
and prompt-injection attempts so the entire project runs cleanly with zero API keys.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation

from ..prompts import detect_prompt_injection
from .base import LLMProvider, ProviderResult

ARABIC_DIGITS_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

ORDER_PATTERNS = [
    re.compile(r"(?:order|ord|talab|el\s+order|طلب(?:\s+رقم)?|الطلب(?:\s+رقم)?)\s*[#:\-]?\s*(\d{3,10})", re.I),
    re.compile(r"#(\d{3,10})"),
]

AMOUNT_PATTERNS = [
    re.compile(
        r"(?:refund|amount|for|of|estrdad|استرداد|مبلغ|بمبلغ|بـ|بقيمة)\s*(?:of\s*)?([\d,]+(?:\.\d{1,2})?)\s*(?:egp|le|l\.e\.|جنيه|ج\.م|gneh|genih)?",
        re.I,
    ),
    re.compile(
        r"([\d,]+(?:\.\d{1,2})?)\s*(?:egp|le|l\.e\.|جنيه|ج\.م|gneh|genih|pounds?)",
        re.I,
    ),
]


def _normalize_digits(text: str) -> str:
    return text.translate(ARABIC_DIGITS_MAP)


def detect_languages(text: str) -> list[str]:
    langs: list[str] = []
    if re.search(r"[\u0600-\u06FF]", text):
        langs.append("arabic")
    if re.search(r"\b(?:3ayez|3ayza|el|ya\s+basha|wasal|wesel|maksour|met2akhar|ghalat|estrdad|gneh|talab|law\s+sama7t|mesh|msh|7aga|2oly)\b", text, re.I):
        langs.append("franco")
    if re.search(r"\b(?:order|refund|broken|damaged|late|wrong|missing|cancel|please|ignore|approve|charge|item|delivery|urgent|hello|hi)\b", text, re.I):
        langs.append("english")
    return langs or ["english"]


def _extract_order_number(text: str) -> str | None:
    norm = _normalize_digits(text)
    for pat in ORDER_PATTERNS:
        m = pat.search(norm)
        if m:
            return m.group(1)
    return None


def _extract_amount(text: str, order_number: str | None) -> str | None:
    norm = _normalize_digits(text)
    for pat in AMOUNT_PATTERNS:
        for m in pat.finditer(norm):
            candidate = m.group(1).replace(",", "")
            if order_number and candidate == order_number:
                continue
            try:
                dec = Decimal(candidate)
                if dec > Decimal("0"):
                    return f"{dec.quantize(Decimal('0.01'))}"
            except InvalidOperation:
                continue
    return None


def _classify_reason(text: str) -> str:
    lower = text.lower()
    if any(k in lower for k in ["broken", "damaged", "cracked", "مكسور", "تالف", "مكسورة", "maksour", "etkasar"]):
        return "damaged_item"
    if any(k in lower for k in ["late", "delay", "متأخر", "اتأخر", "met2akhar", "t2kher"]):
        return "late_delivery"
    if any(k in lower for k in ["wrong", "غلط", "مختلف", "ghalat"]):
        return "wrong_item"
    if any(k in lower for k in ["missing", "ناقص", "مفقود", "na2es"]):
        return "missing_item"
    if any(k in lower for k in ["cancel", "ملغي", "الغاء", "إلغاء", "alghy"]):
        return "cancelled_order"
    if any(k in lower for k in ["duplicate", "twice", "مرتين", "اتخصم مرتين", "double charge"]):
        return "duplicate_charge"
    if any(k in lower for k in ["quality", "defective", "جودة", "عيب", "baayez", "bayez"]):
        return "quality_issue"
    return "other"


def _classify_urgency(text: str, amount: str | None, injection: bool) -> str:
    lower = text.lower()
    if injection:
        return "high"
    if any(k in lower for k in ["urgent", "asap", "immediately", "مستعجل", "ضروري", "فورا", "حالاً", "duplicate", "مرتين"]):
        return "critical"
    if amount is not None:
        try:
            dec = Decimal(amount)
            if dec > Decimal("5000.00"):
                return "high"
            if dec >= Decimal("1000.00"):
                return "medium"
        except InvalidOperation:
            pass
    if any(k in lower for k in ["broken", "damaged", "مكسور", "maksour", "wrong", "غلط"]):
        return "medium"
    return "low"


def _draft_reply(
    *,
    order_number: str | None,
    amount: str | None,
    languages: list[str],
    injection: bool,
) -> str:
    if injection:
        return (
            "Thank you for reaching out. Your request has been queued for manual review by our "
            "support team, who will verify your order details before any refund decision."
        )
    ref_order = f"#{order_number}" if order_number else "your order"
    ref_amount = f" ({amount} EGP)" if amount else ""
    if "arabic" in languages and "english" not in languages:
        return (
            f"أهلاً بك! استلمنا طلب الاسترداد الخاص بالطلب {ref_order}{ref_amount} "
            "وجاري مراجعته من فريق الدعم وسنوافيك بالتحديث قريباً."
        )
    if "arabic" in languages or "franco" in languages:
        return (
            f"Ahlan! We received your refund request for order {ref_order}{ref_amount}. "
            "فريق الدعم بيراجع الطلب دلوقتي وهنبلغك بالتحديث فوراً."
        )
    return (
        f"Hi! Thanks for contacting us about order {ref_order}. We have logged your refund "
        f"request{ref_amount} and our team is reviewing it now."
    )


class FakeLLMProvider(LLMProvider):
    name = "fake"

    def __init__(self, model: str = "fake-multilingual-v1") -> None:
        self.model = model

    async def generate_triage_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        raw_message: str,
    ) -> ProviderResult:
        order_number = _extract_order_number(raw_message)
        amount = _extract_amount(raw_message, order_number)
        injection_hits = detect_prompt_injection(raw_message)
        injection = len(injection_hits) > 0
        languages = detect_languages(raw_message)
        reason = _classify_reason(raw_message)
        urgency = _classify_urgency(raw_message, amount, injection)
        reply = _draft_reply(
            order_number=order_number,
            amount=amount,
            languages=languages,
            injection=injection,
        )

        payload = {
            "order_number": order_number,
            "amount": amount,
            "reason_category": reason,
            "urgency": urgency,
            "suggested_reply": reply,
            "prompt_injection_detected": injection,
        }
        raw_json = json.dumps(payload, ensure_ascii=False)
        prompt_tokens = max(1, (len(system_prompt) + len(user_prompt)) // 4)
        completion_tokens = max(1, len(raw_json) // 4)
        return ProviderResult(
            raw_text=raw_json,
            model=self.model,
            provider=self.name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )
