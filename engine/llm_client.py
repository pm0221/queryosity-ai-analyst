"""Provider-agnostic structured LLM client (Groq primary, Gemini & Ollama supported)."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

import requests
from dotenv import load_dotenv

load_dotenv()


def _get_secret(key: str, default: str = "") -> str:
    val = os.getenv(key, "").strip()
    if val:
        return val
    # Fall back to Streamlit secrets if running inside Streamlit Cloud
    try:
        import streamlit as st

        if key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return default


def _extract_json_object(raw: str) -> dict[str, Any]:
    """Parse JSON safely even if wrapped in markdown code fences or prose."""
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start : end + 1]
        parsed = json.loads(candidate)
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"Model did not return a valid JSON object: {raw[:240]}")


@dataclass
class LLMConfig:
    provider: str = "groq"
    model: str = "openai/gpt-oss-120b"
    api_key: str = ""
    ollama_url: str = "http://localhost:11434"

    @classmethod
    def from_env(
        cls,
        provider: str | None = None,
        model: str | None = None,
        api_key_override: str | None = None,
    ) -> "LLMConfig":
        chosen_provider = (provider or _get_secret("LLM_PROVIDER", "groq")).lower()
        if chosen_provider == "groq":
            return cls(
                provider="groq",
                model=model or _get_secret("GROQ_MODEL", "openai/gpt-oss-120b"),
                api_key=api_key_override or _get_secret("GROQ_API_KEY", ""),
            )
        if chosen_provider == "gemini":
            return cls(
                provider="gemini",
                model=model or _get_secret("GEMINI_MODEL", "gemini-2.5-flash"),
                api_key=api_key_override or _get_secret("GEMINI_API_KEY", ""),
            )
        if chosen_provider == "ollama":
            return cls(
                provider="ollama",
                model=model or _get_secret("OLLAMA_MODEL", "qwen2.5-coder:7b"),
                ollama_url=_get_secret("OLLAMA_URL", "http://localhost:11434"),
            )
        raise ValueError(f"Unsupported LLM provider: {chosen_provider}")


class LLMClient:
    """Unified JSON-mode LLM caller with rate-limit retry handling."""

    def __init__(self, config: LLMConfig | None = None):
        self.config = config or LLMConfig.from_env()
        self.last_latency_ms: int = 0
        self.total_calls: int = 0

    def is_configured(self) -> tuple[bool, str]:
        if self.config.provider == "ollama":
            return True, f"Ollama ({self.config.model})"
        if not self.config.api_key or self.config.api_key.startswith("your_"):
            return (
                False,
                f"Missing {self.config.provider.upper()}_API_KEY. "
                "Add it in .env, Streamlit Secrets, or the sidebar.",
            )
        return True, f"{self.config.provider.title()} ({self.config.model})"

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        ok, msg = self.is_configured()
        if not ok:
            raise RuntimeError(msg)

        last_err: Exception | None = None
        for attempt in range(max_retries):
            t0 = time.perf_counter()
            try:
                if self.config.provider == "groq":
                    raw = self._call_groq(system_prompt, user_prompt, temperature)
                elif self.config.provider == "gemini":
                    raw = self._call_gemini(system_prompt, user_prompt, temperature)
                elif self.config.provider == "ollama":
                    raw = self._call_ollama(system_prompt, user_prompt, temperature)
                else:
                    raise ValueError(f"Unknown provider: {self.config.provider}")

                self.last_latency_ms = int((time.perf_counter() - t0) * 1000)
                self.total_calls += 1
                return _extract_json_object(raw)
            except Exception as exc:
                last_err = exc
                err_str = str(exc).lower()
                if (
                    self.config.provider == "groq"
                    and ("model_not_found" in err_str or "does not exist" in err_str)
                    and attempt < max_retries - 1
                ):
                    fallback = self._pick_available_groq_model()
                    if fallback and fallback != self.config.model:
                        self.config.model = fallback
                        continue
                is_rate_limit = "429" in err_str or "rate" in err_str or "quota" in err_str
                if attempt < max_retries - 1 and is_rate_limit:
                    time.sleep(1.5 * (2**attempt))
                    continue
                if attempt < max_retries - 1 and isinstance(exc, ValueError):
                    time.sleep(0.4)
                    continue
                break

        raise RuntimeError(f"LLM call failed ({self.config.provider}): {last_err}")

    def _pick_available_groq_model(self) -> str | None:
        from groq import Groq

        preferred = [
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-20b",
            "llama-3.3-70b-versatile",
        ]
        try:
            client = Groq(api_key=self.config.api_key)
            available = {m.id for m in client.models.list().data}
            for candidate in preferred:
                if candidate in available:
                    return candidate
            for mid in sorted(available):
                if not any(skip in mid for skip in ("whisper", "orpheus", "guard")):
                    return mid
        except Exception:
            return None
        return None

    def _call_groq(self, system_prompt: str, user_prompt: str, temperature: float) -> str:
        from groq import Groq

        client = Groq(api_key=self.config.api_key)
        resp = client.chat.completions.create(
            model=self.config.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        return resp.choices[0].message.content or "{}"

    def _call_gemini(self, system_prompt: str, user_prompt: str, temperature: float) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.config.api_key)
        resp = client.models.generate_content(
            model=self.config.model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=temperature,
                response_mime_type="application/json",
            ),
        )
        return resp.text or "{}"

    def _call_ollama(self, system_prompt: str, user_prompt: str, temperature: float) -> str:
        url = self.config.ollama_url.rstrip("/") + "/api/chat"
        payload = {
            "model": self.config.model,
            "stream": False,
            "format": "json",
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = requests.post(url, json=payload, timeout=45)
        resp.raise_for_status()
        data = resp.json()
        return data.get("message", {}).get("content", "{}")
